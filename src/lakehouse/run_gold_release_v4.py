"""Execute approved Gold publication with reconciliation."""

import argparse
import json
import os
import re
import subprocess
import tempfile

from pathlib import Path
from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.gold_approval_v4 import verify_live_plan
from lakehouse.gold_release_ledger_v4 import (
    RELEASE,
    mark_running,
    finalize_release,
)
from lakehouse.gold_manifest_v4 import (
    build_manifest,
    write_manifest,
    read_manifest,
)
from lakehouse.silver_publication_v4 import read_json
from lakehouse.statistical_ledger_v4 import lock
from lakehouse.validation_contract_v4 import digest


def run_spark(bundle):

    receipts = []

    with tempfile.TemporaryDirectory(
        prefix="medharmoniq-plan.",
        dir="/tmp",
    ) as directory:

        tmp = Path(directory)
        tmp.chmod(0o755)

        path = tmp / "plan.json"
        path.write_text(json.dumps(bundle))
        path.chmod(0o644)

        with subprocess.Popen(
            [
                "bash",
                "src/lakehouse/run_spark.sh",
                "assess_gold_spark_v4.py",
            ],
            env={
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE": str(path),
                "MEDHARMONIQ_ENABLE_IF": "0",
            },
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as proc:

            for line in proc.stdout:

                if re.match(
                    r"^\d{2}/\d{2}/\d{2}.* (INFO|DEBUG) ",
                    line,
                ):
                    continue

                if line.lstrip().startswith("[Stage "):
                    continue

                if line.startswith("GOLD_GATE_RECEIPT:"):
                    receipts.append(json.loads(
                        line.split(":", 1)[1]
                    ))
                else:
                    print(line, end="", flush=True)

            if proc.wait() != 0:
                raise RuntimeError("Gold Spark execution failed")

    if len(receipts) != 1:
        raise RuntimeError("Invalid Gold execution receipt")

    return receipts[0]


def execute_release(engine, s3, release_id):

    started = False

    try:

        with engine.begin() as conn:

            lock(conn)

            row = conn.execute(text(f"""
                SELECT *
                FROM {RELEASE}
                WHERE release_id = :id
            """), {"id": release_id}).mappings().one_or_none()

            if row is None:
                raise ValueError("Release not registered")

            if row["status"] == "PUBLISHED":

                manifest = read_manifest(
                    s3,
                    row["manifest_key"],
                    row["manifest_sha256"],
                )

                if manifest["release_id"] != release_id:
                    raise RuntimeError("Release identity mismatch")

                print("GOLD ALREADY PUBLISHED")
                return manifest

            if row["status"] != "PLANNED":
                raise RuntimeError(
                    "Release requires reconciliation: "
                    + row["status"]
                )

            plan = read_json(
                s3,
                row["plan_key"],
                row["plan_sha256"],
            )

            if plan["release_id"] != release_id:
                raise RuntimeError("Release plan mismatch")

            bundle = verify_live_plan(conn, s3, plan)

            mark_running(conn, release_id)

        started = True

        receipt = run_spark(bundle)

        manifest = build_manifest(s3, plan, receipt)

        with engine.begin() as conn:

            lock(conn)

            latest = verify_live_plan(conn, s3, plan)

            if digest(latest) != digest(bundle):
                raise RuntimeError("Release inputs changed")

            if build_manifest(s3, plan, receipt) != manifest:
                raise RuntimeError("Gold artifacts changed")

            key, sha = write_manifest(
                s3, plan, manifest,
            )

            finalize_release(
                conn, plan, key, sha,
            )

        print("RELEASE ID:", release_id)
        print("GOLD MANIFEST:", key)
        print("GOLD ROWS:", manifest["total_gold_rows"])
        print("GOLD PUBLICATION: SUCCESS")

        return manifest

    except Exception:

        if started:

            with engine.begin() as conn:

                lock(conn)

                conn.execute(text(f"""
                    UPDATE {RELEASE}
                    SET status = 'NEEDS_RECONCILE'
                    WHERE release_id = :id
                      AND status = 'RUNNING'
                """), {"id": release_id})

        raise


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--release-id", required=True)
    args = parser.parse_args()

    if not re.fullmatch(
        r"[a-f0-9]{32}", args.release_id
    ):
        parser.error("Invalid release ID")

    engine = get_engine()

    try:
        execute_release(
            engine, get_s3_client(), args.release_id
        )
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
