"""Host launcher for vocabulary Delta staging."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile

from pathlib import Path

from .bronze_reader import get_s3_client
from .vocabulary_reader import read_verified_raw

from .vocabulary_contract import (
    build_contract,
    canonical_bytes,
    BUCKET,
)


ROOT = Path(__file__).resolve().parents[2]
SPARK_LAUNCHER = ROOT / "src/lakehouse/run_spark.sh"
MAX_REPORT_BYTES = 1024 * 1024


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def object_key(path):
    prefix = f"s3a://{BUCKET}/"

    require(
        path.startswith(prefix),
        "Invalid reference path",
    )

    return path[len(prefix):]


def verify_staging(s3, contract):
    key = object_key(
        contract["delta_prefix"]
        + "/_stage_report.json"
    )

    response = s3.get_object(
        Bucket=BUCKET,
        Key=key,
    )

    body = response["Body"]

    try:
        size = response["ContentLength"]

        require(
            0 < size <= MAX_REPORT_BYTES,
            "Invalid staging report size",
        )

        payload = body.read(size + 1)

        require(
            len(payload) == size,
            "Incomplete staging report",
        )

    finally:
        body.close()

    report = json.loads(payload)

    require(
        canonical_bytes(report) == payload,
        "Noncanonical staging report",
    )

    require(
        report["status"]
        == "VOCABULARY_DELTA_STAGED",
        "Invalid staging status",
    )

    for field in (
        "version_id",
        "attempt_id",
        "contract_sha256",
        "schema_sha256",
        "delta_prefix",
    ):
        require(
            report[field] == contract[field],
            f"Staging identity mismatch: {field}",
        )

    require(
        report["publication_ready"] is False,
        "Unexpected publication state",
    )

    require(
        set(report["tables"])
        == set(contract["tables"]),
        "Incomplete Delta table set",
    )

    require(
        report["tables_written"] == 6,
        "Unexpected table count",
    )

    total_rows = 0

    for table, entry in contract["tables"].items():
        result = report["tables"][table]

        require(
            result["status"] == "PASS"
            and result["snapshot_version"] == 0,
            f"Invalid table result: {table}",
        )

        require(
            result["target_path"] == entry["target_path"]
            and result["source_path"] == entry["source_path"],
            f"Table path mismatch: {table}",
        )

        require(
            type(result["source_rows"]) is int
            and result["source_rows"] > 0
            and result["source_rows"]
            == result["target_rows"],
            f"Row mismatch: {table}",
        )

        for field in (
            "schema_verified",
            "row_count_verified",
            "profile_verified",
        ):
            require(
                result[field] is True,
                f"Missing verification: {table}.{field}",
            )

        log_key = object_key(
            entry["target_path"]
            + "/_delta_log/00000000000000000000.json"
        )

        head = s3.head_object(
            Bucket=BUCKET,
            Key=log_key,
        )

        require(
            head["ContentLength"] > 0,
            f"Empty Delta log: {table}",
        )

        require(
            head.get("VersionId") not in (
                None, "", "null"
            ),
            f"Unversioned Delta log: {table}",
        )

        total_rows += result["target_rows"]

        print(
            f"[PASS] {table}: Delta log version 0",
            flush=True,
        )

    require(
        total_rows
        == report["total_source_rows"]
        == report["total_target_rows"],
        "Total row count mismatch",
    )

    return report


def run(version):
    s3 = get_s3_client()

    try:
        before = read_verified_raw(s3, version)

        contract = build_contract(before)

        print(
            "[PASS] Vocabulary contract verified",
            flush=True,
        )

        print(
            "Attempt:", contract["attempt_id"],
            flush=True,
        )

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as directory:

            plan = Path(directory) / "plan.json"

            plan.write_bytes(
                canonical_bytes(contract)
            )

            plan.chmod(0o644)

            env = os.environ.copy()
            env["MEDHARMONIQ_PLAN_FILE"] = str(plan)

            subprocess.run(
                [
                    "bash",
                    str(SPARK_LAUNCHER),
                    "process_vocabulary.py",
                    "--contract",
                    "/execution-plan.json",
                ],
                cwd=ROOT,
                env=env,
                check=True,
            )

        after = read_verified_raw(s3, version)

        for field in (
            "manifest",
            "manifest_receipt",
            "marker_receipt",
        ):
            require(
                before[field] == after[field],
                f"Source identity changed: {field}",
            )

        require(
            build_contract(
                after,
                attempt_id=contract["attempt_id"],
            ) == contract,
            "Execution contract changed",
        )

        print(
            "[PASS] Post-execution source verification",
            flush=True,
        )

        report = verify_staging(s3, contract)

        print(
            "\n===== VOCABULARY STAGING ACCEPTANCE =====",
            flush=True,
        )

        print(
            json.dumps({
                "status": report["status"],
                "version_id": report["version_id"],
                "attempt_id": report["attempt_id"],
                "delta_prefix": report["delta_prefix"],
                "tables_written": report["tables_written"],
                "total_source_rows": report["total_source_rows"],
                "total_target_rows": report["total_target_rows"],
                "total_data_files": report["total_data_files"],
                "publication_ready": False,
            }, indent=2),
            flush=True,
        )

        print(
            "===== VOCABULARY STAGING ACCEPTANCE PASSED =====",
            flush=True,
        )

    finally:
        s3.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    args = parser.parse_args()

    run(args.version)


if __name__ == "__main__":
    main()
