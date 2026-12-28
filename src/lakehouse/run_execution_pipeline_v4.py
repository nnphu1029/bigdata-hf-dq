"""Orchestrate approved correction execution and DQ verification."""

import argparse
import re
import subprocess
import sys

from pathlib import Path

from sqlalchemy import text

from hf_omop_demo.db import get_engine
from lakehouse.bronze_reader import get_s3_client

from lakehouse.execution_publication_v4 import (
    EXECUTION,
    publish_approved_plan,
    read_registered_plan,
)

from lakehouse.recheck_ledger_v4 import LEDGER
from lakehouse.review_control_v4 import RUN


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):

    if not condition:
        raise RuntimeError(message)


def run_module(module, *args, capture=False):

    command = [
        sys.executable,
        "-m",
        "lakehouse." + module,
        *args,
    ]

    if not capture:

        subprocess.run(
            command,
            cwd=ROOT,
            check=True,
        )

        return []

    receipts = []

    with subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    ) as proc:

        for line in proc.stdout:

            print(line, end="", flush=True)

            if line.startswith(("OUTPUT:", "SHA256:")):
                receipts.append(line.strip())

        require(
            proc.wait() == 0,
            module + " failed",
        )

    return receipts


def execution_state(engine, run_id):

    with engine.connect() as conn:

        return conn.execute(text(f"""
            SELECT
                e.execution_id,
                e.status,
                r.status AS run_status
            FROM {EXECUTION} e
            JOIN {RUN} r USING (correction_run_id)
            WHERE e.correction_run_id = :id
        """), {"id": run_id}).mappings().first()


def verified_recheck(engine, execution_id):

    with engine.connect() as conn:

        exists = conn.execute(text("""
            SELECT to_regclass(:name)
        """), {"name": LEDGER}).scalar_one()

        if exists is None:
            return None

        return conn.execute(text(f"""
            SELECT dq_run_id, manifest_sha256,
                   comparison_sha256
            FROM {LEDGER}
            WHERE execution_id = :id
        """), {
            "id": execution_id
        }).mappings().first()


def parse_recheck_receipt(lines):

    receipts = []

    for index, line in enumerate(lines):

        if not line.startswith("OUTPUT:"):
            continue

        output = line.split(":", 1)[1].strip()

        match = re.fullmatch(
            r"s3a://silver/silver_correction_revision_v4/"
            r".+/execution_id=[a-f0-9]{32}/"
            r"dq_recheck/dq_run_id=([a-f0-9]{32})/"
            r"manifest\.json",
            output,
        )

        if match is None:
            continue

        require(
            index + 1 < len(lines)
            and lines[index + 1].startswith("SHA256:"),
            "Missing DQ recheck manifest SHA256",
        )

        digest = lines[index + 1].split(
            ":", 1
        )[1].strip()

        require(
            re.fullmatch(r"[a-f0-9]{64}", digest)
            is not None,
            "Invalid DQ recheck manifest SHA256",
        )

        receipts.append(
            (match.group(1), digest)
        )

    require(
        len(receipts) == 1,
        "Expected one DQ recheck publication receipt",
    )

    return receipts[0]


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--correction-run-id",
        required=True,
    )

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    args = parser.parse_args()

    run_id = args.correction_run_id

    require(
        re.fullmatch(r"[a-f0-9]{32}", run_id),
        "Invalid correction run ID",
    )

    engine = get_engine()
    s3 = get_s3_client()

    try:

        existing = execution_state(engine, run_id)

        if existing is not None:

            require(
                existing["status"] in ("PLANNED", "APPLIED"),
                "Execution unavailable; reconciliation may be required",
            )

            execution_id = existing["execution_id"]

            if existing["status"] == "APPLIED":

                verified = verified_recheck(
                    engine, execution_id
                )

                if verified is not None:

                    print("EXECUTION ID:", execution_id)
                    print("DQ RUN ID:", verified["dq_run_id"])
                    print("RESULT: ALREADY_VERIFIED")
                    return

                raise RuntimeError(
                    "Execution applied but recheck not verified. "
                    "Inspect existing recheck artifacts before retry."
                )

        else:

            published = publish_approved_plan(
                engine, s3, run_id
            )

            execution_id = published["execution_id"]

        plan = read_registered_plan(
            engine, s3, execution_id
        )

        kind = str(plan["operation"]).lower()

        require(
            kind in ("update", "delete"),
            "Unsupported execution operation",
        )

        runner = (
            "run_registered_update_v4"
            if kind == "update"
            else "run_registered_delete_v4"
        )

        print("EXECUTION ID:", execution_id)
        print("OPERATION:", kind.upper())

        run_module(
            runner,
            "--execution-id", execution_id,
        )

        state = execution_state(engine, run_id)

        require(
            state is not None
            and state["execution_id"] == execution_id
            and state["status"] == "APPLIED"
            and state["run_status"] == "APPLIED_RECHECK_REQUIRED",
            "Execution publication not confirmed",
        )

        recheck_args = [
            "--execution-id", execution_id,
        ]

        if args.allow_partial:
            recheck_args.append("--allow-partial")

        receipts = run_module(
            "run_dq_recheck_v4",
            *recheck_args,
            capture=True,
        )

        dq_run_id, recheck_sha = parse_recheck_receipt(
            receipts
        )

        run_module(
            "recheck_ledger_v4",
            "--execution-id", execution_id,
            "--dq-run-id", dq_run_id,
            "--recheck-sha", recheck_sha,
        )

        verified = verified_recheck(
            engine, execution_id
        )

        require(
            verified is not None
            and verified["dq_run_id"] == dq_run_id
            and verified["manifest_sha256"] == recheck_sha,
            "Verified recheck registration missing",
        )

        print("========== EXECUTION PIPELINE ==========")
        print("EXECUTION ID:", execution_id)
        print("DQ RUN ID:", dq_run_id)
        print("STATUS: VERIFIED")
        print("SUCCESSOR: USER_DECISION_REQUIRED")
        print("RESULT: SUCCESS")

    finally:

        s3.close()
        engine.dispose()


if __name__ == "__main__":
    main()
