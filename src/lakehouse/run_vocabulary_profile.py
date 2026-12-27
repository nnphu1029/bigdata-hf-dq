"""Host launcher for distributed vocabulary profiling."""

from __future__ import annotations

import argparse
import os
import subprocess
import tempfile

from pathlib import Path

from .bronze_reader import get_s3_client
from .vocabulary_reader import read_verified_raw

from .vocabulary_contract import (
    build_contract,
    canonical_bytes,
)


ROOT = Path(__file__).resolve().parents[2]
SPARK_LAUNCHER = ROOT / "src/lakehouse/run_spark.sh"


def run(version):
    s3 = get_s3_client()

    try:
        before = read_verified_raw(s3, version)
        contract = build_contract(before)

        print(
            "[PASS] Vocabulary execution contract verified",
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
                    "profile_vocabulary.py",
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
            if before[field] != after[field]:
                raise RuntimeError(
                    f"Vocabulary changed: {field}"
                )

        after_contract = build_contract(
            after,
            attempt_id=contract["attempt_id"],
        )

        if (
            canonical_bytes(after_contract)
            != canonical_bytes(contract)
        ):
            raise RuntimeError(
                "Execution contract changed"
            )

        print(
            "[PASS] Post-execution source verification",
            flush=True,
        )

        print(
            "===== VOCABULARY PROFILE ACCEPTANCE PASSED =====",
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
