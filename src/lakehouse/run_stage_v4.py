"""Host-side staging coordinator and completion guard."""

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import uuid

from pathlib import Path

from lakehouse.bronze_reader import get_s3_client
from lakehouse.compile_mapping_plan_v3 import compile_batch
from lakehouse.execution_guard import verify_execution_plan
from lakehouse.mapping_storage import encode_json
from lakehouse.staging_reader_v4 import read_verified_staging


ROOT = Path(__file__).resolve().parents[2]
MAX_REPORT_BYTES = 16 * 1024 * 1024


def run(source, batch_id, approval_id, allow_partial):

    s3 = get_s3_client()

    identity = {
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
    }

    try:
        plan = compile_batch(
            s3, source, batch_id, approval_id
        )

        plan = verify_execution_plan(
            s3,
            plan,
            **identity,
            allow_partial=allow_partial,
        )

        attempt_id = uuid.uuid4().hex

        prefix = (
            "harmonization_staging_v4/"
            f"source={source}/"
            f"batch_id={batch_id}/"
            f"approval_id={approval_id}/"
            f"attempt_id={attempt_id}/"
        )

        print("Attempt ID:", attempt_id, flush=True)
        print("Staging prefix:", prefix, flush=True)

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as work:

            path = Path(work) / "plan.json"

            path.write_bytes(encode_json(plan))
            path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE": str(path),
            }

            subprocess.run(
                [
                    "bash",
                    str(ROOT / "src/lakehouse/run_spark.sh"),
                    "stage_harmonization_v4.py",
                    "--plan", "/execution-plan.json",
                    "--attempt-id", attempt_id,
                ],
                cwd=ROOT,
                env=env,
                check=True,
            )

        verify_execution_plan(
            s3,
            plan,
            **identity,
            allow_partial=allow_partial,
        )

        print("[PASS] Post-staging approval verification")

        report_key = prefix + "_stage_report.json"

        response = s3.get_object(
            Bucket="silver",
            Key=report_key,
        )

        body = response["Body"]

        try:
            if not 0 < response["ContentLength"] <= MAX_REPORT_BYTES:
                raise RuntimeError("Invalid stage report size")

            payload = body.read(MAX_REPORT_BYTES + 1)
        finally:
            body.close()

        if len(payload) != response["ContentLength"]:
            raise RuntimeError("Stage report size mismatch")

        report = json.loads(payload)

        expected = {
            **identity,
            "attempt_id": attempt_id,
            "plan_sha256": plan["plan_sha256"],
            "plan_status": plan["status"],
        }

        for key, value in expected.items():
            if report[key] != value:
                raise RuntimeError(f"Stage report mismatch: {key}")

        if set(report["tables"]) != set(plan["tables"]):
            raise RuntimeError("Staged table mismatch")

        expected_artifacts = set(plan["tables"]) | {
            "_person_key_map",
            "_person_lineage",
            "_quarantine",
        }

        expected_artifacts |= {
            f"_{table}_lineage"
            for table in plan["tables"]
            if table != "person"
        }

        if set(report["artifacts"]) != expected_artifacts:
            raise RuntimeError("Staging artifact mismatch")

        if report["schema_issues"] != plan["issues"]:
            raise RuntimeError("Schema issue mismatch")

        status = (
            "STAGED_PARTIAL"
            if plan["issues"] or report["record_quarantine_count"]
            else "STAGED_COMPLETE"
        )

        if report["status"] != status:
            raise RuntimeError("Invalid staging status")

        # Confirm the initial Delta transaction log exists
        # for every expected artifact.

        for name in sorted(expected_artifacts):

            s3.head_object(
                Bucket="silver",
                Key=(
                    prefix + name
                    + "/_delta_log/00000000000000000000.json"
                ),
            )

        marker = {
            "schema_version": 1,
            **expected,
            "status": status,
            "report_key": report_key,
            "report_sha256": hashlib.sha256(payload).hexdigest(),
        }

        s3.put_object(
            Bucket="silver",
            Key=prefix + "_STAGED",
            Body=encode_json(marker),
            ContentType="application/json",
            IfNoneMatch="*",
        )

        print("[PASS] Staging marker committed")

        verified = read_verified_staging(
            s3,
            source,
            batch_id,
            approval_id,
            attempt_id,
            allow_partial=allow_partial,
        )

        if verified["marker"] != marker:
            raise RuntimeError(
                "Committed staging marker mismatch"
            )

        if verified["report"] != report:
            raise RuntimeError(
                "Committed staging report mismatch"
            )

        print("[PASS] Post-commit staging verification")

        print(json.dumps({
            "attempt_id": attempt_id,
            "status": status,
            "tables": report["tables"],
            "record_quarantine_count":
                report["record_quarantine_count"],
            "schema_issues": len(report["schema_issues"]),
        }, indent=2))

        print("===== STAGING V4 ACCEPTANCE PASSED =====")

        return attempt_id

    finally:
        s3.close()


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--approval-id", required=True)
    parser.add_argument("--allow-partial", action="store_true")

    args = parser.parse_args()

    run(
        args.source,
        args.batch_id,
        args.approval_id,
        args.allow_partial,
    )


if __name__ == "__main__":
    main()
