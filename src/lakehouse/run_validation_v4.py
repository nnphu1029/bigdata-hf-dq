"""Host coordinator for read-only staging validation."""

import argparse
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

            subprocess.run(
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
                check=True,
            )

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

        print(
            "===== SCHEMA VALIDATION V4 ACCEPTANCE PASSED =====",
            flush=True,
        )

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
