"""Build non-executable DELETE preflight plans."""

import argparse
import json

from pathlib import Path

from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.silver_publication_v4 import read_json

from lakehouse.review_reader_v4 import (
    read_verified_proposals,
)

from lakehouse.review_control_v4 import (
    RUN,
    PROPOSAL,
)


def require(condition, message):

    if not condition:
        raise RuntimeError(message)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--manifest-key", required=True)
    parser.add_argument("--rule", required=True)
    parser.add_argument("--output", required=True)

    parser.add_argument(
        "--verify-only",
        action="store_true",
    )

    args = parser.parse_args()

    engine = get_engine()
    s3 = get_s3_client()

    try:

        snapshot = read_verified_proposals(
            s3, args.manifest_key
        )

        matching = [
            item
            for item in snapshot["proposals"].values()
            if item["rule_id"] == args.rule
            and item["ops_count"] > 0
        ]

        require(
            len(matching) == 1,
            "Expected exactly one matching proposal",
        )

        selected = matching[0]

        table = {
            "CONDITION_DUPLICATE_CANDIDATE":
                "condition_occurrence",
            "MEASUREMENT_DUPLICATE_CANDIDATE":
                "measurement",
            "DRUG_DUPLICATE_CANDIDATE":
                "drug_exposure",
        }[args.rule]

        with engine.connect() as conn:

            row = conn.execute(text(f"""
                SELECT
                    r.status,
                    r.manifest_sha256,
                    p.proposal_sha256,
                    p.operations_sha256,
                    p.ops_count
                FROM {RUN} r
                JOIN {PROPOSAL} p USING (correction_run_id)
                WHERE r.correction_run_id = :id
                  AND p.proposal_id = :proposal_id
            """), {
                "id": snapshot["correction_run_id"],
                "proposal_id": selected["proposal_id"],
            }).mappings().one()

            require(
                row["status"] == "OPEN"
                and row["manifest_sha256"]
                == snapshot["manifest_sha256"]
                and row["proposal_sha256"]
                == selected["proposal_sha256"]
                and row["operations_sha256"]
                == selected["operations_sha256"]
                and row["ops_count"]
                == selected["ops_count"],
                "Review ledger identity mismatch",
            )

        manifest = read_json(
            s3, args.manifest_key
        )

        plan = {
            "schema_version": 1,

            "mode": "READ_ONLY_PREFLIGHT",
            "execution_authorized": False,

            "correction_run_id":
                snapshot["correction_run_id"],

            "contract": snapshot["contract"],

            "table": table,

            "rule_id": args.rule,

            "group_id": selected["group_id"],

            "proposal_sha256":
                selected["proposal_sha256"],

            "operations_sha256":
                selected["operations_sha256"],

            "operation_count":
                selected["ops_count"],

            "proposals_path":
                "s3a://silver/" + manifest["proposals_key"],

            "proposal_manifest_sha256":
                snapshot["manifest_sha256"],
        }

        output = Path(args.output)

        if args.verify_only:

            require(
                json.loads(output.read_text()) == plan,
                "Preflight input changed",
            )

            print("[PASS] Preflight input re-verification")

        else:

            output.write_text(
                json.dumps(
                    plan,
                    ensure_ascii=False,
                    indent=2,
                )
            )

            print("[PASS] Read-only preflight plan")
            print("[PASS] Proposal and review ledger identity")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
