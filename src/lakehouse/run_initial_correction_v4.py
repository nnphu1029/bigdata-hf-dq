"""Orchestrate initial B4 correction proposal publication."""

import argparse
import os
import re
import json
import subprocess
import tempfile

from pathlib import Path

from sqlalchemy import text
from botocore.exceptions import ClientError

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.correction_reader_v4 import CorrectionReader
from lakehouse.correction_storage_v4 import read_json_rows

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest

from lakehouse.review_control_v4 import (
    RUN,
    init_review_ledger_v4,
    register_published_run,
)

from lakehouse.review_reader_v4 import (
    read_verified_proposals,
)


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def exists(s3, key):

    try:
        s3.head_object(Bucket="silver", Key=key)
        return True

    except ClientError as exc:

        if exc.response["Error"]["Code"] in (
            "404", "NoSuchKey", "NotFound"
        ):
            return False

        raise


def has_objects(s3, prefix):

    result = s3.list_objects_v2(
        Bucket="silver",
        Prefix=prefix + "/",
        MaxKeys=1,
    )

    return bool(result.get("KeyCount", 0))


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--approval-id", required=True)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--dq-run-id", required=True)
    parser.add_argument("--correction-run-id", required=True)

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    args = parser.parse_args()

    require(
        re.fullmatch(
            r"[A-Za-z0-9_-]{1,128}",
            args.source,
        ),
        "Invalid source",
    )

    for field in (
        "batch_id",
        "approval_id",
        "attempt_id",
        "dq_run_id",
        "correction_run_id",
    ):
        require(
            re.fullmatch(
                r"[a-f0-9]{32}",
                getattr(args, field),
            ),
            f"Invalid identity: {field}",
        )

    identity = {
        key: getattr(args, key)
        for key in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
            "dq_run_id",
            "allow_partial",
        )
    }

    run_id = args.correction_run_id

    suffix = "/".join([
        f"source={args.source}",
        f"batch_id={args.batch_id}",
        f"approval_id={args.approval_id}",
        f"attempt_id={args.attempt_id}",
        f"dq_run_id={args.dq_run_id}",
        f"correction_run_id={run_id}",
    ])

    input_prefix = "correction_input_v4/" + suffix
    proposal_prefix = "correction_proposals_v4/" + suffix

    input_key = input_prefix + "/manifest.json"
    proposal_key = proposal_prefix + "/manifest.json"

    engine = get_engine()
    s3 = get_s3_client()

    try:

        contract = CorrectionReader(
            s3, **identity
        ).contract

        require(
            "predecessor_execution_id" not in contract,
            "Use successor runner for revision inputs",
        )

        init_review_ledger_v4(engine)

        with engine.connect() as conn:

            active = conn.execute(text(f"""
                SELECT correction_run_id
                FROM {RUN}
                WHERE source = :source
                  AND batch_id = :batch_id
                  AND status <> 'CLOSED'
            """), identity).scalar_one_or_none()

            registered = conn.execute(text(f"""
                SELECT manifest_key, status
                FROM {RUN}
                WHERE correction_run_id = :id
            """), {"id": run_id}).mappings().first()

        if registered is not None:

            require(
                registered["manifest_key"] == proposal_key,
                "Registered run identity mismatch",
            )

            snapshot = read_verified_proposals(
                s3, proposal_key
            )

            require(
                digest(snapshot["contract"]) == digest(contract),
                "Registered correction input changed",
            )

            print("CORRECTION RUN ALREADY REGISTERED")
            print("CORRECTION RUN ID:", run_id)
            print("STATUS:", registered["status"])
            print("RESULT: SUCCESS")
            return

        require(
            active is None,
            "Another active correction run exists",
        )

        print("[PASS] Published correction input")
        print("[PASS] Active correction run guard")

        if exists(s3, proposal_key):

            snapshot = read_verified_proposals(
                s3, proposal_key
            )

            require(
                digest(snapshot["contract"]) == digest(contract),
                "Published correction input changed",
            )

            require(
                snapshot["correction_run_id"] == run_id,
                "Published correction run mismatch",
            )

            print("[PASS] Existing proposal publication")

        else:

            require(
                not has_objects(s3, proposal_prefix),
                "Incomplete proposal publication; use a new run ID",
            )

            if exists(s3, input_key):

                prepared = read_json(s3, input_key)

                require(
                    prepared["status"] == "PREPARED"
                    and prepared["output_prefix"] == input_prefix
                    and digest(prepared["contract"]) == digest(contract)
                    and prepared["receipt"]["correction_run_id"] == run_id,
                    "Prepared input identity mismatch",
                )

                print("[PASS] Existing preparation")

            else:

                require(
                    not has_objects(s3, input_prefix),
                    "Incomplete preparation; use a new run ID",
                )

                bundle = {
                    "correction": contract,
                    "correction_run_id": run_id,
                    "output_uri": "s3a://silver/" + input_prefix,
                }

                with tempfile.TemporaryDirectory(
                    prefix="medharmoniq-plan.",
                    dir="/tmp",
                ) as tmp:

                    path = Path(tmp) / "plan.json"

                    path.write_text(
                        json.dumps(bundle),
                        encoding="utf-8",
                    )

                    os.chmod(tmp, 0o755)
                    os.chmod(path, 0o644)

                    env = {
                        **os.environ,
                        "MEDHARMONIQ_PLAN_FILE": str(path),
                        "PYTHONPATH": str(ROOT / "src"),
                    }

                    subprocess.run(
                        [
                            "bash",
                            "src/lakehouse/run_spark.sh",
                            "prepare_correction_v4.py",
                        ],
                        cwd=ROOT,
                        env=env,
                        check=True,
                    )

                receipts = read_json_rows(
                    s3,
                    input_prefix + "/receipt/",
                )

                require(
                    len(receipts) == 1,
                    "Invalid preparation receipt",
                )

                receipt = receipts[0]

                require(
                    receipt["correction_run_id"] == run_id
                    and receipt["dq_manifest_sha256"]
                    == contract["dq_manifest_sha256"]
                    and receipt["cdm_mutations"] == 0
                    and receipt["target_count"]
                    == receipt["snapshot_count"]
                    and receipt["issue_count"]
                    == contract["dq_artifacts"]["issues_detail"]["rows"]
                    and receipt["group_count"]
                    == contract["dq_artifacts"]["issue_groups"]["rows"],
                    "Preparation receipt mismatch",
                )

                write_once(
                    s3,
                    input_key,
                    {
                        "schema_version": 1,
                        "status": "PREPARED",
                        "output_prefix": input_prefix,
                        "contract": contract,
                        "receipt": receipt,
                    },
                )

                print("[PASS] Preparation published")

            subprocess.run(
                [
                    os.sys.executable,
                    "-m",
                    "lakehouse.run_correction_agent_v4",
                    "--manifest-key",
                    input_key,
                ],
                cwd=ROOT,
                check=True,
            )

        result = register_published_run(
            engine,
            s3,
            proposal_key,
        )

        print("========== INITIAL CORRECTION ==========")
        print("CORRECTION RUN ID:", run_id)
        print("PROPOSALS:", result["total_proposals"])
        print("REGISTERED:", result["created"])
        print("APPROVALS CREATED: 0")
        print("CDM MUTATIONS: 0")
        print("MANIFEST KEY:", proposal_key)
        print("RESULT: SUCCESS")

    finally:
        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
