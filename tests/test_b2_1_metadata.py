"""B2.1 regression: real sampling/profiling, in-memory S3, no Spark/network."""
from collections import Counter
from copy import deepcopy
import hashlib
import io
import json
import unittest
from unittest.mock import patch

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from agent.harmonizer.orchestrator import HarmonizationOrchestrator
from lakehouse import bronze, bronze_reader, execution_guard
from lakehouse.batch_proposer import propose_batch
from lakehouse.hashing import canonical_sha256
from lakehouse.propose_harmonization import propose_dataset


SOURCE = "b2_metadata_test"
BATCH = "a" * 32
APPROVAL = "b" * 32
PROPOSAL = "c" * 32
IDENTITY = dict(source=SOURCE, batch_id=BATCH, approval_id=APPROVAL)
ROWS = [
    {"patient_id": "P001", "gender": "M", "year_of_birth": "1970"},
    {"patient_id": "P002", "gender": "F", "year_of_birth": "1980"},
]


class MemoryS3:
    def __init__(self, formats=("csv", "ndjson", "parquet"), version=3):
        self.prefix = bronze.batch_prefix(SOURCE, BATCH)
        self.marker = self.prefix + "_SUCCESS"
        self.manifest_key = self.prefix + "manifest.json"
        self.objects = {}
        self.calls = Counter()
        self.after_read = None
        datasets = []
        for i, fmt in enumerate(formats):
            dataset_id = f"file-{i:04d}"
            key = self.prefix + f"part-{i:04d}.{fmt}"
            if fmt == "csv":
                raw = pd.DataFrame(ROWS).to_csv(index=False).encode()
            elif fmt in ("ndjson", "jsonl"):
                raw = ("\n".join(json.dumps(row) for row in ROWS) + "\n").encode()
            elif fmt == "json":
                raw = json.dumps(ROWS).encode()
            elif fmt == "parquet":
                target = io.BytesIO()
                pq.write_table(pa.Table.from_pylist(ROWS), target)
                raw = target.getvalue()
            else:
                raise ValueError(fmt)
            etag = '"' + hashlib.md5(raw).hexdigest() + '"'
            self.objects[key] = {"data": raw, "ETag": etag, "VersionId": f"v{i}"}
            datasets.append({
                "dataset_id": dataset_id, "key": key, "source_key": key,
                "name": key.rsplit("/", 1)[1], "sheet": None, "format": fmt,
                "records": len(ROWS), "columns": list(ROWS[0]),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "size_bytes": len(raw), "etag": etag, "version_id": f"v{i}",
                "non_null_counts": {name: len(ROWS) for name in ROWS[0]},
            })
        self.manifest = {
            "schema_version": version, "source": SOURCE, "batch_id": BATCH,
            "status": "READY", "total_records": len(ROWS) * len(datasets),
            "dataset_count": len(datasets), "datasets": datasets,
            "files": datasets,
        }

    def list_objects_v2(self, *, Bucket, Prefix, MaxKeys):
        if Bucket != "bronze" or Prefix != self.marker:
            raise AssertionError((Bucket, Prefix))
        self.calls["ready"] += 1
        return {"Contents": [{"Key": self.marker}]}

    def head_object(self, *, Bucket, Key):
        if Bucket != "bronze":
            raise AssertionError(Bucket)
        self.calls["head"] += 1
        item = self.objects[Key]
        return {"ContentLength": len(item["data"]), "ETag": item["ETag"],
                "VersionId": item["VersionId"]}

    def get_object(self, *, Bucket, Key, IfMatch=None, VersionId=None, Range=None):
        if Bucket != "bronze":
            raise AssertionError(Bucket)
        if Key == self.manifest_key:
            self.calls["manifest"] += 1
            return {"Body": io.BytesIO(json.dumps(self.manifest).encode())}
        self.calls["sample_get"] += 1
        item = self.objects[Key]
        if IfMatch != item["ETag"] or VersionId != item["VersionId"]:
            raise RuntimeError("Conditional read rejected")
        data = item["data"]
        answer = {}
        if Range:
            start, end = map(int, Range.removeprefix("bytes=").split("-"))
            answer["ContentRange"] = f"bytes {start}-{end}/{len(data)}"
            data = data[start:end+1]
        answer.update(Body=io.BytesIO(data), ContentLength=len(data))
        if self.after_read:
            self.after_read(Key)
        return answer


class SamplingTests(unittest.TestCase):
    def test_batch_reads_manifest_twice_and_validates_each_sample(self):
        store = MemoryS3()
        artifacts = []
        result = propose_batch(
            store, HarmonizationOrchestrator(), SOURCE, BATCH,
            sample_rows=1, proposal_id=PROPOSAL, on_proposal=artifacts.append,
        )
        self.assertEqual(result["completed_datasets"], 3)
        self.assertEqual(result["total_rows"], 6)
        self.assertEqual(result["total_sample_rows"], 3)
        self.assertEqual(store.calls["manifest"], 2)
        self.assertEqual(store.calls["ready"], 2)
        self.assertEqual(store.calls["head"], 6)
        self.assertEqual(len(artifacts), 3)
        self.assertEqual(result["manifest_sha256"], canonical_sha256(store.manifest))
        print("RESULT MANIFEST_READS=2 DATASETS=3 HEAD_CHECKS=6")

    def test_context_and_standalone_samples_equivalent(self):
        store = MemoryS3()
        snapshot = bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)
        for item in snapshot.datasets:
            with self.subTest(fmt=item["format"]):
                args = (store, SOURCE, BATCH, item["dataset_id"])
                before, meta_before = bronze_reader.read_sample(*args, sample_rows=1)
                after, meta_after = bronze_reader.read_sample(
                    *args, sample_rows=1, sample_snapshot=snapshot,
                )
                pd.testing.assert_frame_equal(before, after)
                self.assertEqual(meta_before, meta_after)

    def test_heuristic_artifacts_equivalent(self):
        store = MemoryS3()
        agent = HarmonizationOrchestrator()
        snapshot = bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)
        for item in snapshot.datasets:
            args = dict(dataset_id=item["dataset_id"], mode="heuristic", sample_rows=2)
            old = propose_dataset(store, agent, SOURCE, BATCH, **args)
            new = propose_dataset(
                store, agent, SOURCE, BATCH, sample_snapshot=snapshot, **args,
            )
            for key in ("source", "profile"):
                self.assertEqual(old[key], new[key])
            # Runtime metrics and their hash may vary; mapping decisions must not.
            self.assertEqual(old["mapping_spec"]["mappings"],
                             new["mapping_spec"]["mappings"])
            for artifact in (old, new):
                self.assertEqual(artifact["mapping_sha256"],
                                 canonical_sha256(artifact["mapping_spec"]))

    def test_json_array(self):
        # Real ijson dependency is supplied by the project's ML venv.
        import importlib.util
        if importlib.util.find_spec("ijson") is None:
            self.skipTest("ijson not installed in local test environment")
        store = MemoryS3(("json",))
        sample, meta = bronze_reader.read_sample(store, SOURCE, BATCH, sample_rows=1)
        self.assertEqual(sample.iloc[0]["patient_id"], "P001")
        self.assertEqual(meta["sample_rows"], 1)
        self.assertEqual(store.calls["head"], 2)

    def test_legacy_v2_single_dataset(self):
        store = MemoryS3(("csv",), version=2)
        frame, meta = bronze_reader.read_sample(store, SOURCE, BATCH, sample_rows=1)
        self.assertEqual(len(frame), 1)
        self.assertEqual(meta["dataset_id"], "file-0000")
        self.assertEqual(meta["manifest_version"], 2)

    def test_unknown_and_cross_batch_dataset_rejected(self):
        store = MemoryS3()
        snapshot = bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)
        for other_source, other_batch, dataset_id in [
            ("other", BATCH, "file-0000"), (SOURCE, "e" * 32, "file-0000"),
            (SOURCE, BATCH, "file-9999"), (SOURCE, BATCH, None),
        ]:
            with self.subTest(dataset_id=dataset_id, source=other_source):
                with self.assertRaises(ValueError):
                    bronze_reader.read_sample(
                        store, other_source, other_batch, dataset_id,
                        sample_snapshot=snapshot,
                    )
        self.assertEqual(store.calls["sample_get"], 0)

    def test_cross_client_snapshot_rejected(self):
        store = MemoryS3()
        snapshot = bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            bronze_reader.read_sample(
                MemoryS3(), SOURCE, BATCH, "file-0000", sample_snapshot=snapshot,
            )

    def test_changed_object_before_read_rejected(self):
        store = MemoryS3(("csv",))
        snapshot = bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)
        store.objects[snapshot.datasets[0]["key"]]["ETag"] = '"changed"'
        with self.assertRaisesRegex(RuntimeError, "ETag changed"):
            bronze_reader.read_sample(store, SOURCE, BATCH, sample_snapshot=snapshot)
        self.assertEqual(store.calls["sample_get"], 0)

    def test_changed_object_after_read_rejected_for_each_format(self):
        for fmt in ("csv", "ndjson", "parquet"):
            with self.subTest(fmt=fmt):
                store = MemoryS3((fmt,))
                def mutate(key):
                    store.objects[key]["VersionId"] = "changed"
                store.after_read = mutate
                with self.assertRaisesRegex(RuntimeError, "version changed|Conditional"):
                    bronze_reader.read_sample(store, SOURCE, BATCH, sample_rows=1)

    def test_changed_manifest_rejected_before_batch_success(self):
        store = MemoryS3(("csv",))
        def mutate(_artifact):
            store.manifest["changed"] = True
        with self.assertRaisesRegex(RuntimeError, "manifest changed"):
            propose_batch(store, HarmonizationOrchestrator(), SOURCE, BATCH,
                          proposal_id=PROPOSAL, on_proposal=mutate, sample_rows=1)

    def test_invalid_duplicate_dataset_rejected_before_read(self):
        store = MemoryS3()
        store.manifest["datasets"][1]["dataset_id"] = "file-0000"
        with self.assertRaisesRegex(RuntimeError, "Duplicate dataset"):
            bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)
        self.assertEqual(store.calls["sample_get"], 0)

    def test_invalid_row_count_rejected(self):
        store = MemoryS3(("csv",))
        store.manifest["datasets"][0]["records"] = 0
        with self.assertRaisesRegex(RuntimeError, "Invalid dataset row count"):
            bronze_reader.BatchSampleSnapshot(store, SOURCE, BATCH)


def seal(plan):
    plan.pop("plan_sha256", None)
    plan["plan_sha256"] = canonical_sha256(plan)
    return plan


def plan(status="READY"):
    return seal({
        **IDENTITY, "format_version": 4, "execution_mode": "STAGING_ONLY",
        "status": status, "tables": ["person"], "datasets": [],
    })


class GuardTests(unittest.TestCase):
    def test_compile_only_once(self):
        expected = plan()
        with patch.object(execution_guard, "compile_batch", return_value=expected) as compile_:
            self.assertIs(execution_guard.compile_authorized_plan(None, **IDENTITY), expected)
            compile_.assert_called_once_with(None, SOURCE, BATCH, APPROVAL)
        print("RESULT PRE_STAGE_COMPILE_CALLS=1")

    def test_partial_requires_explicit_permission(self):
        with patch.object(execution_guard, "compile_batch", return_value=plan("PARTIAL_READY")):
            with self.assertRaisesRegex(ValueError, "PARTIAL_READY"):
                execution_guard.compile_authorized_plan(None, **IDENTITY)
            self.assertEqual(execution_guard.compile_authorized_plan(
                None, **IDENTITY, allow_partial=True)["status"], "PARTIAL_READY")

    def test_blocked_never_authorized(self):
        with patch.object(execution_guard, "compile_batch", return_value=plan("BLOCKED")):
            with self.assertRaisesRegex(ValueError, "BLOCKED"):
                execution_guard.compile_authorized_plan(None, **IDENTITY, allow_partial=True)

    def test_corrupt_authoritative_plan_rejected(self):
        bad = plan()
        bad["tables"].append("measurement")
        with patch.object(execution_guard, "compile_batch", return_value=bad):
            with self.assertRaisesRegex(ValueError, "SHA256"):
                execution_guard.compile_authorized_plan(None, **IDENTITY)

    def test_wrong_authoritative_identity_rejected(self):
        bad = plan()
        bad["approval_id"] = "d" * 32
        seal(bad)
        with patch.object(execution_guard, "compile_batch", return_value=bad):
            with self.assertRaisesRegex(ValueError, "identity mismatch"):
                execution_guard.compile_authorized_plan(None, **IDENTITY)

    def test_external_plan_still_recompiled(self):
        trusted = plan()
        with patch.object(execution_guard, "compile_batch", return_value=trusted) as compile_:
            self.assertIs(execution_guard.verify_execution_plan(
                None, deepcopy(trusted), **IDENTITY), trusted)
            compile_.assert_called_once_with(None, SOURCE, BATCH, APPROVAL)

    def test_rehashed_untrusted_plan_still_rejected(self):
        trusted = plan()
        forged = deepcopy(trusted)
        forged["tables"].append("measurement")
        seal(forged)
        with patch.object(execution_guard, "compile_batch", return_value=trusted):
            with self.assertRaisesRegex(ValueError, "approved plan"):
                execution_guard.verify_execution_plan(None, forged, **IDENTITY)

    def test_authoritative_error_propagates(self):
        with patch.object(execution_guard, "compile_batch", side_effect=RuntimeError("Bronze changed")):
            with self.assertRaisesRegex(RuntimeError, "Bronze changed"):
                execution_guard.compile_authorized_plan(None, **IDENTITY)


if __name__ == "__main__":
    unittest.main()
