"""Regression and negative tests for staging verification."""

import hashlib
import io
from copy import deepcopy
from unittest.mock import patch

import pytest

from lakehouse import staging_reader_v4 as reader
from lakehouse.mapping_storage import encode_json


SOURCE = "test_hospital"
BATCH = "a" * 32
APPROVAL = "b" * 32
ATTEMPT = "c" * 32

PREFIX = reader.staging_prefix(
    SOURCE, BATCH, APPROVAL, ATTEMPT
)

MARKER_KEY = PREFIX + "_STAGED"
REPORT_KEY = PREFIX + "_stage_report.json"

PLAN_HASH = "d" * 64

ARTIFACTS = sorted([
    "person",
    "_person_key_map",
    "_person_lineage",
    "_quarantine",
])


class FakeS3:

    def __init__(self):
        self.objects = {}
        self.changed_key = None
        self.oversized_key = None

    def put(self, key, payload):
        self.objects[key] = payload

    def head_object(self, Bucket, Key, IfMatch=None):

        assert Bucket == "silver"

        payload = self.objects[Key]

        etag = '"' + hashlib.sha256(
            payload
        ).hexdigest() + '"'

        if Key == self.changed_key:
            etag = '"changed"'

        if IfMatch is not None and IfMatch != etag:
            raise RuntimeError("ETag changed")

        size = len(payload)

        if Key == self.oversized_key:
            size = reader.MAX_ARTIFACT_BYTES + 1

        return {
            "ETag": etag,
            "ContentLength": size,
        }

    def get_object(self, Bucket, Key):

        response = self.head_object(
            Bucket=Bucket,
            Key=Key,
        )

        response["Body"] = io.BytesIO(
            self.objects[Key]
        )

        return response


@pytest.fixture
def fixture():

    plan = {
        "format_version": 4,
        "execution_mode": "STAGING_ONLY",
        "status": "READY",
        "plan_sha256": PLAN_HASH,
        "tables": ["person"],
        "issues": [],
        "datasets": [
            {
                "dataset_id": "file-0000",
                "tables": ["person"],
                "source": {"total_rows": 3},
            }
        ],
    }

    identity = {
        "source": SOURCE,
        "batch_id": BATCH,
        "approval_id": APPROVAL,
        "attempt_id": ATTEMPT,
        "plan_sha256": PLAN_HASH,
        "plan_status": "READY",
        "schema_version": 1,
        "status": "STAGED_COMPLETE",
    }

    report = {
        **identity,
        "tables": {"person": 3},
        "details": {
            "person": {
                "source_observations": 3,
                "accepted_observations": 3,
                "quarantined_observations": 0,
                "unique_persons": 3,
            }
        },
        "artifacts": deepcopy(ARTIFACTS),
        "record_quarantine_count": 0,
        "record_quarantine_summary": [],
        "schema_issues": [],
        "staging_path": (
            "s3a://silver/" + PREFIX.rstrip("/")
        ),
    }

    marker = {
        **identity,
        "report_key": REPORT_KEY,
    }

    s3 = FakeS3()

    for name in ARTIFACTS:
        s3.put(
            PREFIX + name
            + "/_delta_log/00000000000000000000.json",
            b"mock-delta-log",
        )

    return s3, plan, report, marker


def save_metadata(s3, report, marker):

    payload = encode_json(report)

    marker["report_sha256"] = (
        hashlib.sha256(payload).hexdigest()
    )

    s3.put(REPORT_KEY, payload)
    s3.put(MARKER_KEY, encode_json(marker))


def verify(s3, plan, allow_partial=False):

    with patch.object(
        reader,
        "compile_batch",
        return_value=plan,
    ):
        return reader.read_verified_staging(
            s3,
            SOURCE,
            BATCH,
            APPROVAL,
            ATTEMPT,
            allow_partial=allow_partial,
        )


def test_valid_metadata(fixture):

    s3, plan, report, marker = fixture

    save_metadata(s3, report, marker)

    result = verify(s3, plan)

    assert result["status"] == (
        "STAGING_METADATA_VERIFIED"
    )
    assert result["publication_ready"] is False
    assert len(result["delta_logs"]) == 4


@pytest.mark.parametrize(
    "scenario, error, message",
    [
        ("missing_marker", KeyError, "_STAGED"),
        ("wrong_attempt", ValueError, "Marker identity"),
        ("wrong_report_key", ValueError, "report key"),
        ("changed_report", ValueError, "SHA256"),
        ("wrong_version", ValueError, "report version"),
        ("wrong_plan_hash", ValueError, "Authoritative plan"),
        ("partial_plan", ValueError, "not permitted"),
        ("missing_artifact", ValueError, "artifact mismatch"),
        ("wrong_person_count", ValueError, "Person count"),
        ("wrong_quarantine", ValueError, "Quarantine total"),
        ("negative_count", ValueError, "Invalid count"),
        ("boolean_count", ValueError, "Invalid count"),
        ("duplicate_summary", ValueError, "Duplicate quarantine"),
        ("wrong_status", ValueError, "Invalid staging status"),
        ("missing_delta", KeyError, "_delta_log"),
        ("changed_metadata", RuntimeError, "ETag changed"),
        ("oversized_report", ValueError, "artifact size"),
        ("wrong_path", ValueError, "Staging path"),
    ],
)
def test_reject_invalid_metadata(
    fixture, scenario, error, message
):

    s3, plan, report, marker = fixture

    if scenario == "wrong_attempt":
        marker["attempt_id"] = "e" * 32

    elif scenario == "wrong_report_key":
        marker["report_key"] = PREFIX + "other.json"

    elif scenario == "wrong_version":
        report["schema_version"] = 99

    elif scenario == "wrong_plan_hash":
        marker["plan_sha256"] = "e" * 64
        report["plan_sha256"] = "e" * 64

    elif scenario == "partial_plan":
        plan["status"] = "PARTIAL_READY"
        marker["plan_status"] = "PARTIAL_READY"
        report["plan_status"] = "PARTIAL_READY"

    elif scenario == "missing_artifact":
        report["artifacts"].remove("_person_lineage")

    elif scenario == "wrong_person_count":
        report["tables"]["person"] = 2

    elif scenario == "wrong_quarantine":
        report["record_quarantine_count"] = 1

    elif scenario == "negative_count":
        report["tables"]["person"] = -1

    elif scenario == "boolean_count":
        report["tables"]["person"] = True

    elif scenario == "duplicate_summary":

        entry = {
            "target_table": "person",
            "reason_code": "MISSING_PERSON_KEY",
            "count": 1,
        }

        report["record_quarantine_summary"] = [
            entry, deepcopy(entry)
        ]

    elif scenario == "wrong_status":
        report["status"] = "STAGED_PARTIAL"
        marker["status"] = "STAGED_PARTIAL"

    elif scenario == "wrong_path":
        report["staging_path"] = "s3a://silver/other"

    save_metadata(s3, report, marker)

    if scenario == "missing_marker":
        del s3.objects[MARKER_KEY]

    elif scenario == "changed_report":
        s3.objects[REPORT_KEY] += b" "

    elif scenario == "missing_delta":
        del s3.objects[
            PREFIX + "person"
            + "/_delta_log/00000000000000000000.json"
        ]

    elif scenario == "changed_metadata":

        original = s3.head_object

        def changed(Bucket, Key, IfMatch=None):

            if IfMatch is not None:
                raise RuntimeError("ETag changed")

            return original(
                Bucket=Bucket,
                Key=Key,
            )

        s3.head_object = changed

    elif scenario == "oversized_report":
        s3.oversized_key = REPORT_KEY

    with pytest.raises(error, match=message):
        verify(s3, plan)


def test_explicit_partial_permission(fixture):

    s3, plan, report, marker = fixture

    plan["status"] = "PARTIAL_READY"
    plan["issues"] = [{"code": "TEST_SCHEMA_ISSUE"}]

    report["schema_issues"] = plan["issues"]

    for obj in (report, marker):
        obj["plan_status"] = "PARTIAL_READY"
        obj["status"] = "STAGED_PARTIAL"

    save_metadata(s3, report, marker)

    result = verify(
        s3,
        plan,
        allow_partial=True,
    )

    assert result["status"] == (
        "STAGING_METADATA_VERIFIED"
    )
    assert result["publication_ready"] is False
