"""Persist verified correction recheck evidence."""

import argparse
import json
import subprocess

from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.statistical_ledger_v4 import lock
from lakehouse.execution_publication_v4 import EXECUTION

from lakehouse.revision_dq_reader_v4 import (
    build_revision_contract,
    require,
)

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.dq_publication_v4 import build_manifest
from lakehouse.validation_contract_v4 import digest


LEDGER = "analytics.lakehouse_recheck_v4"


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--execution-id", required=True)
    parser.add_argument("--dq-run-id", required=True)
    parser.add_argument("--recheck-sha", required=True)

    args = parser.parse_args()

    receipts = []

    with subprocess.Popen(
        [
            "bash",
            "src/lakehouse/run_dq_comparison_v4.sh",
            args.execution_id,
            args.dq_run_id,
            args.recheck_sha,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ) as proc:

        for line in proc.stdout:

            if line.startswith("COMPARISON_RECEIPT:"):

                receipts.append(json.loads(
                    line.split(":", 1)[1]
                ))

            else:
                print(line, end="", flush=True)

        require(
            proc.wait() == 0,
            "Comparison execution failed",
        )

    require(
        len(receipts) == 1,
        "Expected one comparison receipt",
    )

    receipt = receipts[0]

    engine = get_engine()
    s3 = get_s3_client()

    try:

        with engine.begin() as conn:

            lock(conn)

            contract, before = build_revision_contract(
                conn,
                s3,
                args.execution_id,
                args.dq_run_id,
                allow_partial=True,
            )

            manifest_key = (
                contract["output_prefix"] + "/manifest.json"
            )

            after = read_json(
                s3,
                manifest_key,
                args.recheck_sha,
            )

            expected = build_manifest(s3, contract)

            expected.update({
                "input_mode": "CORRECTION_REVISION",
                "execution_id": args.execution_id,
                "revision_manifest_sha256":
                    contract["publication_sha256"],
                "previous_dq_manifest_sha256":
                    digest(before),
            })

            require(
                digest(after) == digest(expected),
                "DQ recheck publication changed",
            )

            require(
                receipt["before_artifact"]
                == before["artifacts"]["rule_summary"]
                and receipt["after_artifact"]
                == after["artifacts"]["rule_summary"],
                "Comparison artifact mismatch",
            )

            rules = receipt["rules"]

            require(
                len(rules) == 33
                and len({r["rule_id"] for r in rules}) == 33
                and all(
                    r["before"] >= r["after"] >= 0
                    and r["reduction"]
                    == r["before"] - r["after"]
                    for r in rules
                ),
                "Invalid rule comparison",
            )

            execution = conn.execute(text(f"""
                SELECT plan_key, plan_sha256
                FROM {EXECUTION}
                WHERE execution_id = :id
            """), {"id": args.execution_id}).mappings().one()

            execution_plan = read_json(
                s3,
                execution["plan_key"],
                execution["plan_sha256"],
            )

            target_rule = execution_plan["rule_id"]

            target = next(
                r for r in rules
                if r["rule_id"] == target_rule
            )

            require(
                receipt["target_rule"] == target_rule
                and target["before"] > 0
                and target["after"] == 0
                and receipt["regressed_rules"] == 0,
                "Correction target not resolved",
            )

            report = {
                "schema_version": 1,
                "status": "VERIFIED",
                "execution_id": args.execution_id,
                "dq_run_id": args.dq_run_id,
                "revision_manifest_sha256":
                    contract["publication_sha256"],
                "previous_dq_manifest_sha256":
                    digest(before),
                "recheck_manifest_sha256":
                    args.recheck_sha,
                "comparison": receipt,
            }

            report_key = (
                contract["output_prefix"]
                + "/comparison_manifest.json"
            )

            report_sha = digest(report)

            conn.exec_driver_sql(f"""
                CREATE TABLE IF NOT EXISTS {LEDGER} (
                    execution_id VARCHAR(32) PRIMARY KEY
                        REFERENCES {EXECUTION}(execution_id),
                    dq_run_id VARCHAR(32) NOT NULL UNIQUE,
                    manifest_key TEXT NOT NULL,
                    manifest_sha256 VARCHAR(64) NOT NULL,
                    comparison_key TEXT NOT NULL,
                    comparison_sha256 VARCHAR(64) NOT NULL,
                    verified_at TIMESTAMPTZ DEFAULT NOW()
                )
            """)

            write_once(s3, report_key, report)

            conn.execute(text(f"""
                INSERT INTO {LEDGER} (
                    execution_id,
                    dq_run_id,
                    manifest_key,
                    manifest_sha256,
                    comparison_key,
                    comparison_sha256
                )
                VALUES (
                    :execution_id,
                    :dq_run_id,
                    :manifest_key,
                    :manifest_sha256,
                    :comparison_key,
                    :comparison_sha256
                )
                ON CONFLICT (execution_id) DO NOTHING
            """), {
                "execution_id": args.execution_id,
                "dq_run_id": args.dq_run_id,
                "manifest_key": manifest_key,
                "manifest_sha256": args.recheck_sha,
                "comparison_key": report_key,
                "comparison_sha256": report_sha,
            })

            stored = conn.execute(text(f"""
                SELECT dq_run_id, manifest_sha256,
                       comparison_sha256
                FROM {LEDGER}
                WHERE execution_id = :id
            """), {
                "id": args.execution_id,
            }).mappings().one()

            require(
                stored["dq_run_id"] == args.dq_run_id
                and stored["manifest_sha256"] == args.recheck_sha
                and stored["comparison_sha256"] == report_sha,
                "Conflicting recheck registration",
            )

        print("[PASS] Recheck ledger initialized")
        print("[PASS] Comparison evidence published")
        print("[PASS] Verified recheck registered")
        print("CDM MUTATIONS: 0")
        print("RESULT: PASS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
