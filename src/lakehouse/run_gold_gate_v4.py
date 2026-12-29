"""Orchestrate a read-only Gold gate assessment."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile

from pathlib import Path
from uuid import uuid4

from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.gold_lifecycle_v4 import (
    resolve_current_gold_input,
)
from lakehouse.gold_review_snapshot_v4 import (
    publish_snapshot,
    iter_latest_events,
)
from lakehouse.review_control_v4 import PROPOSAL, DECISION
from lakehouse.validation_contract_v4 import (
    canonical_bytes,
    digest,
)
from lakehouse.silver_publication_v4 import write_once
from lakehouse.gold_manifest_v4 import iter_heads


def pending_edits(conn, result):

    if result["review_status"] != "OPEN":
        return None

    return conn.execute(text(f"""
        SELECT COUNT(*)
        FROM {PROPOSAL} p
        LEFT JOIN {DECISION} d
        USING (correction_run_id, proposal_id)
        WHERE p.correction_run_id = :id
          AND p.ops_count > 0
          AND d.proposal_id IS NULL
    """), {
        "id": result["correction_run_id"],
    }).scalar_one()


def verify_shards(s3, snapshot):

    for shard, head in iter_heads(
        s3, "silver", snapshot["shards"], lambda item: item["key"]
    ):

        if (
            head["ETag"] != shard["etag"]
            or head["ContentLength"] != shard["size_bytes"]
            or head.get("VersionId") != shard["version_id"]
            or head["Metadata"].get("sha256") != shard["sha256"]
        ):
            raise RuntimeError("Review snapshot changed")


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--threshold", type=int, default=90)
    parser.add_argument("--allow-partial", action="store_true")

    parser.add_argument("--assessment-id")
    args = parser.parse_args()

    if args.assessment_id and not re.fullmatch(
        r"[a-f0-9]{32}", args.assessment_id
    ):
        parser.error("Invalid assessment ID")

    if not 1 <= args.threshold <= 100:
        parser.error("Threshold must be between 1 and 100")

    engine = get_engine()
    s3 = get_s3_client()

    assessment_id = args.assessment_id or uuid4().hex

    try:

        with engine.begin() as conn:

            current = resolve_current_gold_input(
                conn, s3,
                args.source,
                args.batch_id,
                allow_partial=args.allow_partial,
            )

            contract = current["contract"]

            prefix = (
                "gold_preparation_v4/"
                f"batch_id={contract['batch_id']}/"
                f"assessment_id={assessment_id}"
            )

            pending = pending_edits(conn, current)

            snapshot = publish_snapshot(
                conn, s3, contract, prefix + "/review",
            )

        verify_shards(s3, snapshot)

        plan = {
            "contract": contract,
            "review_snapshot": snapshot,
            "threshold": args.threshold,
        }

        receipts = []

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as directory:

            tmp = Path(directory)
            tmp.chmod(0o755)

            path = tmp / "plan.json"
            path.write_text(json.dumps(plan))
            path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE": str(path),
                "MEDHARMONIQ_ENABLE_IF": "0",
            }

            with subprocess.Popen(
                [
                    "bash",
                    "src/lakehouse/run_spark.sh",
                    "assess_gold_spark_v4.py",
                ],
                env=env,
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
                    raise RuntimeError("Gold Spark job failed")

        if len(receipts) != 1:
            raise RuntimeError("Missing Gold gate receipt")

        gate = receipts[0]

        if (
            gate["dq_run_id"] != contract["dq_run_id"]
            or gate["dq_manifest_sha256"]
                != contract["dq_manifest_sha256"]
            or gate["review_sha256"]
                != snapshot["decisions_sha256"]
            or gate["threshold"] != args.threshold
            or gate["cdm_mutations"] != 0
        ):
            raise RuntimeError("Invalid gate receipt")

        verify_shards(s3, snapshot)

        with engine.begin() as conn:

            latest = resolve_current_gold_input(
                conn, s3,
                args.source,
                args.batch_id,
                allow_partial=args.allow_partial,
            )

            if digest(latest) != digest(current):
                raise RuntimeError("Gold input changed")

            if pending_edits(conn, latest) != pending:
                raise RuntimeError("Review state changed")

            sha = hashlib.sha256()
            count = 0

            for event in iter_latest_events(
                conn, contract["dq_run_id"]
            ):
                sha.update(canonical_bytes(event) + b"\n")
                count += 1

            if (
                sha.hexdigest() != snapshot["decisions_sha256"]
                or count != snapshot["decision_count"]
            ):
                raise RuntimeError("Statistical review changed")

            blockers = []

            if not gate["passed"]:
                blockers.append("QUALITY_THRESHOLD_OR_GLOBAL_ERROR")

            if pending is None:
                blockers.append("CURRENT_DQ_REVIEW_REQUIRED")
            elif pending > 0:
                blockers.append("PENDING_CORRECTION_PROPOSALS")

            report = {
                **gate,
                "assessment_id": assessment_id,
                "source": contract["source"],
                "batch_id": contract["batch_id"],
                "approval_id": contract["approval_id"],
                "attempt_id": contract["attempt_id"],
                "correction_run_id": current["correction_run_id"],
                "silver_publication_sha256":
                    contract["silver_publication_sha256"],
                "contract_sha256": digest(contract),
                "review_snapshot_sha256": digest(snapshot),
                "review_snapshot_key":
                    prefix + "/review/manifest.json",
                "allow_partial": args.allow_partial,
                "review_status": current["review_status"],
                "pending_edits": pending,
                "partial": contract["partial"],
                "release_blockers": blockers,
                "release_ready": not blockers,
                "status": "ASSESSED",
            }

            write_once(
                s3,
                prefix + "/assessment.json",
                report,
            )

        print(json.dumps(report, indent=2))
        print("ASSESSMENT:", prefix + "/assessment.json")
        print("GOLD GATE ASSESSMENT: SUCCESS")

    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
