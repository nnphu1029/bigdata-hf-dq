"""Generate V4 correction proposals using the existing agent."""

import argparse
import hashlib
import json
import tempfile

from dataclasses import asdict

from agent.correction.engine import build_proposal
from agent.correction.models import validate_proposal_ops

from lakehouse.bronze_reader import get_s3_client
from lakehouse.correction_reader_v4 import CorrectionReader

from lakehouse.correction_storage_v4 import (
    CorrectionStorageV4,
    read_json_rows,
    index_group_objects,
    group_objects,
)

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest

from lakehouse.proposal_safety_v4 import (
    enforce_proposal_safety,
)


DUPLICATE_RULES = {
    "CONDITION_DUPLICATE_CANDIDATE",
    "MEASUREMENT_DUPLICATE_CANDIDATE",
    "DRUG_DUPLICATE_CANDIDATE",
}


def verify_group(group, contract):

    expected = {
        "batch_id": contract["batch_id"],
        "dq_run_id": contract["dq_run_id"],
        "publication_sha256":
            contract["silver_publication_sha256"],
    }

    for key, value in expected.items():

        if group.get(key) != value:
            raise ValueError(
                f"Group identity mismatch: {key}"
            )


def load_group_findings(s3, manifest, group, object_index=None):

    gid = group["group_id"]

    prefix = (
        manifest["output_prefix"]
        + f"/findings/group_id={gid}/"
    )

    rows = read_json_rows(
        s3, prefix, objects=group_objects(object_index, prefix)
    )

    if len(rows) != int(group["issue_count"]):
        raise ValueError("Group finding count mismatch")

    if len({row["issue_id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate issue ID")

    findings = []
    expected_ids = set()

    for row in rows:

        verify_group(row, manifest["contract"])

        for key in (
            "engine",
            "rule_id",
            "table_name",
            "severity",
            "category",
            "issue_type",
        ):
            if row.get(key) != group.get(key):
                raise ValueError(
                    f"Finding group mismatch: {key}"
                )

        if row["engine"] != "SPARK_SQL":
            continue

        if row["scope"] != "RECORD":
            continue

        rid = int(row["record_id"])

        if rid <= 0:
            raise ValueError("Invalid finding record ID")

        evidence = json.loads(
            row["evidence_json"] or "{}"
        )

        if not isinstance(evidence, dict):
            raise ValueError("Invalid finding evidence")

        findings.append((rid, evidence))
        expected_ids.add(rid)

        if row["rule_id"] in DUPLICATE_RULES:
            expected_ids.update(
                int(value)
                for value in evidence.get(
                    "duplicate_record_ids", []
                )
            )

    return findings, expected_ids


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--manifest-key",
        required=True,
    )

    args = parser.parse_args()

    s3 = get_s3_client()

    try:

        manifest = read_json(s3, args.manifest_key)

        if manifest["status"] != "PREPARED":
            raise ValueError("Correction input not prepared")

        if args.manifest_key != (
            manifest["output_prefix"] + "/manifest.json"
        ):
            raise ValueError("Manifest path mismatch")

        contract = manifest["contract"]
        receipt = manifest["receipt"]

        identity = {
            key: contract[key]
            for key in (
                "source",
                "batch_id",
                "approval_id",
                "attempt_id",
                "dq_run_id",
            )
        }

        current = CorrectionReader(
            s3,
            **identity,
            allow_partial=contract["partial"],
        ).contract

        if digest(current) != digest(contract):
            raise RuntimeError("Correction input changed")

        if receipt["dq_manifest_sha256"] != (
            contract["dq_manifest_sha256"]
        ):
            raise RuntimeError("Preparation receipt mismatch")

        groups = read_json_rows(
            s3,
            manifest["output_prefix"] + "/groups/",
        )

        if len(groups) != receipt["group_count"]:
            raise RuntimeError("Group count mismatch")

        if len({g["group_id"] for g in groups}) != len(groups):
            raise RuntimeError("Duplicate group ID")

        if sum(
            int(g["issue_count"])
            for g in groups
        ) != receipt["issue_count"]:
            raise RuntimeError("Issue reconciliation failed")

        findings_index = snapshots_index = None
        if len(groups) > 1:
            findings_index = index_group_objects(
                s3, manifest["output_prefix"] + "/findings/"
            )
        if sum(g["engine"] == "SPARK_SQL" for g in groups) > 1:
            snapshots_index = index_group_objects(
                s3, manifest["output_prefix"] + "/snapshots/"
            )

        output = manifest["output_prefix"].replace(
            "correction_input_v4/",
            "correction_proposals_v4/",
            1,
        )

        fixable = manual = operations = snapshots_read = 0

        hasher = hashlib.sha256()

        print("========== CORRECTION PROPOSALS V4 ==========")

        with tempfile.TemporaryFile(mode="w+b") as stream:

            for group in groups:

                verify_group(group, contract)

                findings, expected_ids = load_group_findings(
                    s3,
                    manifest,
                    group,
                    object_index=findings_index,
                )

                reader = None

                table = str(
                    group.get("table_name") or ""
                ).lower()

                if group["engine"] == "SPARK_SQL" and findings:

                    reader = CorrectionStorageV4(
                        s3,
                        manifest,
                        group["group_id"],
                        table,
                        expected_ids,
                        object_index=snapshots_index,
                    )

                    snapshots_read += len(reader.rows)

                proposal = build_proposal(
                    reader,
                    {
                        **group,
                        "findings": findings,
                    },
                    llm=None,
                )

                validate_proposal_ops(proposal.ops)

                proposal = enforce_proposal_safety(
                    proposal,
                    reader,
                    findings,
                )

                validate_proposal_ops(proposal.ops)

                record = {
                    **asdict(proposal),
                    **identity,

                    "correction_run_id":
                        receipt["correction_run_id"],

                    "source_engine": group["engine"],
                    "severity": group["severity"],

                    "issue_count":
                        int(group["issue_count"]),

                    "silver_publication_sha256":
                        contract["silver_publication_sha256"],

                    "dq_manifest_sha256":
                        contract["dq_manifest_sha256"],

                    "delta_version":
                        reader.version if reader else None,

                    "auto_fixable": proposal.auto_fixable,
                    "affected_rows": proposal.affected_rows,

                    "operation_count": len(proposal.ops),

                    "fingerprint": proposal.fingerprint(),

                    "status": "PENDING_REVIEW",
                }

                payload = (
                    json.dumps(
                        record,
                        ensure_ascii=False,
                        allow_nan=False,
                    ) + "\n"
                ).encode("utf-8")

                stream.write(payload)
                hasher.update(payload)

                operations += len(proposal.ops)

                if proposal.auto_fixable:
                    fixable += 1
                else:
                    manual += 1

                print(
                    f"{proposal.rule_id:40} "
                    f"{proposal.fix_type:28} "
                    f"ops={len(proposal.ops):>5} "
                    f"risk={proposal.risk}"
                )

            if snapshots_read != receipt["snapshot_count"]:
                raise RuntimeError(
                    "Snapshot reconciliation failed"
                )

            if fixable + manual != len(groups):
                raise RuntimeError(
                    "Proposal reconciliation failed"
                )

            size = stream.tell()
            stream.seek(0)

            key = output + "/proposals.jsonl"

            s3.put_object(
                Bucket="silver",
                Key=key,
                Body=stream,
                ContentLength=size,
                ContentType="application/x-ndjson",
                IfNoneMatch="*",
                Metadata={
                    "sha256": hasher.hexdigest(),
                },
            )

            stored = s3.head_object(
                Bucket="silver",
                Key=key,
            )

            if stored["ContentLength"] != size:
                raise RuntimeError("Proposal size mismatch")

            if stored["Metadata"].get("sha256") != (
                hasher.hexdigest()
            ):
                raise RuntimeError("Proposal digest metadata mismatch")

        summary = {
            "total_issues": receipt["issue_count"],
            "total_groups": len(groups),

            "total_proposals": fixable + manual,
            "fixable_proposals": fixable,
            "manual_proposals": manual,

            "total_operations": operations,
            "snapshots_read": snapshots_read,
            "applied_operations": 0,
        }

        write_once(
            s3,
            output + "/manifest.json",
            {
                "schema_version": 1,
                "status": "PUBLISHED",
                "review_status": "PENDING_REVIEW",
                "mode": "RULE_ONLY",
                "contract": contract,

                "correction_run_id":
                    receipt["correction_run_id"],

                "input_manifest_sha256":
                    digest(manifest),

                "proposals_key": key,
                "proposals_sha256":
                    hasher.hexdigest(),

                "summary": summary,
            },
        )

        print("========== CORRECTION SUMMARY ==========")
        print(json.dumps(summary, indent=2))
        print("OUTPUT: s3a://silver/" + output)
        print("[PASS] Proposal validation")
        print("[PASS] Proposal publication")
        print("CDM MUTATIONS: 0")
        print("RESULT: PASS")

    finally:
        s3.close()


if __name__ == "__main__":
    main()
