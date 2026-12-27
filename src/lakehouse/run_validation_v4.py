"""Host coordinator for read-only staging validation."""

import argparse
import hashlib
import json

from botocore.exceptions import ClientError
import os
import subprocess
import tempfile

from pathlib import Path

from lakehouse.bronze_reader import get_s3_client

from lakehouse.staging_reader_v4 import (
    read_verified_staging,
)

from lakehouse.validation_contract_v4 import (
    build_contract,
    canonical_bytes,
)


ROOT = Path(__file__).resolve().parents[2]


RESULT_PREFIX = "VALIDATION_RESULT_JSON="

REQUIRED_VALIDATIONS = (
    "integrity",
    "concept_validation",
    "lineage_validation",
    "quarantine_validation",
)


def verify_validation_result(result, contract):

    if result["status"] != "STAGING_INTEGRITY_VERIFIED":
        raise RuntimeError("Invalid validation status")

    for field in (
        "attempt_id",
        "snapshot_version",
        "contract_sha256",
    ):
        if result[field] != contract[field]:
            raise RuntimeError(
                f"Validation identity mismatch: {field}"
            )

    if set(result["tables"]) != set(contract["tables"]):
        raise RuntimeError("Validation table mismatch")

    for table, item in result["tables"].items():
        if item["status"] != "PASS":
            raise RuntimeError(
                f"Schema validation failed: {table}"
            )

    if result["artifacts_opened"] != len(
        contract["artifacts"]
    ):
        raise RuntimeError("Validation artifact mismatch")

    for field in REQUIRED_VALIDATIONS:
        if result[field]["status"] != "PASS":
            raise RuntimeError(
                f"Validation failed: {field}"
            )

    for field in (
        "omop_data_scan_completed",
        "concept_validation_completed",
        "lineage_validation_completed",
        "quarantine_validation_completed",
    ):
        if result.get(field) is not True:
            raise RuntimeError(
                f"Incomplete validation: {field}"
            )

    for table, expected in contract["tables"].items():
        actual = result["integrity"]["tables"][table]
        if actual["actual_rows"] != expected:
            raise RuntimeError(
                f"Validation row count mismatch: {table}"
            )

    if (
        result["quarantine_validation"]["statistics"]["rows"]
        != contract["record_quarantine_count"]
    ):
        raise RuntimeError("Quarantine count mismatch")


def persist_validation_report(s3, contract, result):

    verify_validation_result(result, contract)

    prefix = (
        "harmonization_validation_v4/"
        f"source={contract['source']}/"
        f"batch_id={contract['batch_id']}/"
        f"approval_id={contract['approval_id']}/"
        f"attempt_id={contract['attempt_id']}"
    )

    report = {
        "schema_version": 1,
        "status": "VALIDATED",
        "source": contract["source"],
        "batch_id": contract["batch_id"],
        "approval_id": contract["approval_id"],
        "attempt_id": contract["attempt_id"],
        "contract_sha256": contract["contract_sha256"],
        "plan_sha256": contract["plan_sha256"],
        "staging_path": contract["staging_path"],
        "snapshot_version": contract["snapshot_version"],
        "tables": contract["tables"],
        "artifacts": contract["artifacts"],
        "record_quarantine_count": (
            contract["record_quarantine_count"]
        ),
        "publication_ready": False,
        "validation": result,
    }

    payload = canonical_bytes(report)
    sha256 = hashlib.sha256(payload).hexdigest()

    # Content-addressed report: repeated identical validation
    # does not overwrite or duplicate an existing report.
    key = f"{prefix}/{sha256}/validation_report.json"

    try:
        s3.put_object(
            Bucket="silver",
            Key=key,
            Body=payload,
            ContentType="application/json",
            Metadata={"sha256": sha256},
            IfNoneMatch="*",
        )

    except ClientError as exc:
        code = exc.response["Error"]["Code"]
        if code not in ("PreconditionFailed", "412"):
            raise

    response = s3.get_object(
        Bucket="silver",
        Key=key,
    )

    body = response["Body"]

    try:
        stored = body.read(len(payload) + 1)
    finally:
        body.close()

    if stored != payload:
        raise RuntimeError(
            "Persisted validation report mismatch"
        )

    print(
        "[PASS] Validation report persisted",
        flush=True,
    )

    print(
        "VALIDATION_REPORT_KEY=" + key,
        flush=True,
    )

    print(
        "VALIDATION_REPORT_SHA256=" + sha256,
        flush=True,
    )

    return {
        "key": key,
        "sha256": sha256,
    }


def run(
    source,
    batch_id,
    approval_id,
    attempt_id,
    allow_partial=False,
):

    s3 = get_s3_client()

    def verify():

        return read_verified_staging(
            s3,
            source,
            batch_id,
            approval_id,
            attempt_id,
            allow_partial=allow_partial,
        )

    try:

        before = verify()

        contract = build_contract(before)

        print(
            "[PASS] Pre-validation staging verification",
            flush=True,
        )

        print(
            "Validation contract SHA256:",
            contract["contract_sha256"],
            flush=True,
        )

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as work:

            path = Path(work) / "plan.json"

            path.write_bytes(
                canonical_bytes(contract)
            )

            path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE": str(path),
            }

            result = None

            with subprocess.Popen(
                [
                    "bash",
                    str(
                        ROOT
                        / "src/lakehouse/run_spark.sh"
                    ),
                    "validate_staging_schema_v4.py",
                    "--contract",
                    "/execution-plan.json",
                ],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            ) as process:

                duplicate_result = False

                for line in process.stdout:

                    if line.startswith(RESULT_PREFIX):

                        if result is not None:
                            duplicate_result = True

                        result = json.loads(
                            line[len(RESULT_PREFIX):]
                        )

                    else:
                        print(
                            line,
                            end="",
                            flush=True,
                        )

                returncode = process.wait()

                if returncode:
                    raise subprocess.CalledProcessError(
                        returncode,
                        process.args,
                    )

                if duplicate_result:
                    raise RuntimeError(
                        "Duplicate Spark validation result"
                    )

            if result is None:
                raise RuntimeError(
                    "Missing Spark validation result"
                )

            verify_validation_result(result, contract)

        after = verify()

        after_contract = build_contract(after)

        if (
            canonical_bytes(contract)
            != canonical_bytes(after_contract)
        ):
            raise RuntimeError(
                "Staging contract changed during validation"
            )

        for field in (
            "marker_receipt",
            "report_receipt",
            "delta_logs",
        ):

            if before[field] != after[field]:
                raise RuntimeError(
                    f"Staging identity changed: {field}"
                )

        print(
            "[PASS] Post-validation staging verification",
            flush=True,
        )

        receipt = persist_validation_report(
            s3,
            contract,
            result,
        )

        print(
            "===== SCHEMA VALIDATION V4 ACCEPTANCE PASSED =====",
            flush=True,
        )

        return receipt

    finally:
        s3.close()


def main():

    parser = argparse.ArgumentParser()

    for field in (
        "source",
        "batch-id",
        "approval-id",
        "attempt-id",
    ):
        parser.add_argument(
            "--" + field,
            required=True,
        )

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    args = parser.parse_args()

    run(
        args.source,
        args.batch_id,
        args.approval_id,
        args.attempt_id,
        args.allow_partial,
    )


if __name__ == "__main__":
    main()
