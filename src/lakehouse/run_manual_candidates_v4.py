"""Prepare immutable manual candidates with one Spark job."""

import argparse
import json
import os
import subprocess
import sys
import tempfile

from pathlib import Path

from lakehouse.bronze_reader import get_s3_client

ROOT = Path(__file__).resolve().parents[2]


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest-key", required=True)
    parser.add_argument("--selection-id", required=True)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(
        prefix="medharmoniq-plan.",
        dir="/tmp",
    ) as tmp:

        directory = Path(tmp)
        path = directory / "plan.json"

        command = [
            sys.executable,
            "-m",
            "lakehouse.manual_selection_plan_v4",
            "--manifest-key", args.manifest_key,
            "--selection-id", args.selection_id,
            "--output", str(path),
        ]

        subprocess.run(command, cwd=ROOT, check=True)

        directory.chmod(0o755)
        path.chmod(0o644)

        plan = json.loads(path.read_text())
        prefix = plan["output_prefix"]

        s3 = get_s3_client()

        try:
            existing = s3.list_objects_v2(
                Bucket="silver",
                Prefix=prefix + "/",
                MaxKeys=1,
            ).get("KeyCount", 0)

            receipt = prefix + "/receipt/_SUCCESS"

            complete = bool(s3.list_objects_v2(
                Bucket="silver",
                Prefix=receipt,
                MaxKeys=1,
            ).get("KeyCount", 0))

        finally:
            s3.close()

        if complete:

            # Reverify and reuse instead of restarting Spark.
            print("PASS: EXISTING MANUAL CANDIDATES")

        elif existing:

            raise RuntimeError(
                "Incomplete candidate artifact; use a new selection ID"
            )

        else:

            subprocess.run(
                [
                    "bash",
                    "src/lakehouse/run_spark.sh",
                    "manual_candidates_v4.py",
                ],
                cwd=ROOT,
                env={
                    **os.environ,
                    "MEDHARMONIQ_PLAN_FILE": str(path),
                    "MEDHARMONIQ_ENABLE_IF": "0",
                },
                check=True,
            )

        subprocess.run(
            command + ["--verify-only", "--publish"],
            cwd=ROOT,
            check=True,
        )

        print("MANUAL MANIFEST:", prefix + "/manifest.json")
        print("RESULT: MANUAL CANDIDATES READY")


if __name__ == "__main__":
    main()
