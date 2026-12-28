"""Orchestrate controlled rollback and DQ verification."""

import argparse
import re
import subprocess
import sys

from pathlib import Path

from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.rollback_revision_v4 import ROLLBACK
from lakehouse.recheck_ledger_v4 import LEDGER
from lakehouse.review_control_v4 import RUN


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):

    if not condition:
        raise RuntimeError(message)


def rollback_state(engine, execution_id):

    with engine.connect() as conn:

        exists = conn.execute(text("""
            SELECT to_regclass(:name)
        """), {"name": ROLLBACK}).scalar_one()

        if exists is None:
            return None

        return conn.execute(text(f"""
            SELECT rollback_id,
                   execution_id,
                   correction_run_id,
                   status,
                   reviewer,
                   reason
            FROM {ROLLBACK}
            WHERE execution_id = :id
        """), {
            "id": execution_id
        }).mappings().first()


def execution_state(engine, execution_id):

    with engine.connect() as conn:

        return conn.execute(text(f"""
            SELECT e.execution_id,
                   e.status,
                   r.status AS run_status
            FROM {EXECUTION} e
            JOIN {RUN} r USING (correction_run_id)
            WHERE e.execution_id = :id
        """), {
            "id": execution_id
        }).mappings().first()


def validate_request(execution_id, reviewer, reason):

    require(
        re.fullmatch(r"[a-f0-9]{32}", execution_id),
        "Invalid execution ID",
    )

    require(
        1 <= len(reviewer.strip()) <= 128
        and 8 <= len(reason.strip()) <= 2000,
        "Reviewer and valid reason required",
    )

    require(
        not any(
            char in reviewer or char in reason
            for char in ("\r", "\n", "\x00")
        ),
        "Invalid review input",
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--execution-id", required=True
    )

    parser.add_argument(
        "--reviewer", required=True
    )

    parser.add_argument(
        "--reason", required=True
    )

    parser.add_argument(
        "--confirm", action="store_true"
    )

    args = parser.parse_args()

    execution_id = args.execution_id
    reviewer = args.reviewer.strip()
    reason = args.reason.strip()

    validate_request(
        execution_id, reviewer, reason
    )

    require(
        args.confirm,
        "Explicit rollback confirmation required",
    )

    engine = get_engine()

    try:

        existing = rollback_state(
            engine, execution_id
        )

        if existing is not None:

            require(
                existing["reviewer"] == reviewer
                and existing["reason"] == reason,
                "Conflicting rollback request",
            )

            if existing["status"] == "VERIFIED":

                print(
                    "ROLLBACK ID:",
                    existing["rollback_id"],
                )

                print("RESULT: ALREADY_VERIFIED")
                return

            raise RuntimeError(
                "Rollback already published but not verified. "
                "Inspect recheck artifacts before retry."
            )

        state = execution_state(
            engine, execution_id
        )

        require(
            state is not None
            and state["status"] == "APPLIED"
            and state["run_status"]
            == "APPLIED_RECHECK_REQUIRED",
            "Execution not eligible for rollback",
        )

        with engine.connect() as conn:

            verified = conn.execute(text(f"""
                SELECT EXISTS (
                    SELECT 1 FROM {LEDGER}
                    WHERE execution_id = :id
                )
            """), {
                "id": execution_id
            }).scalar_one()

        require(
            verified,
            "Verified execution recheck required",
        )

        subprocess.run(
            [
                sys.executable,
                "-m",
                "lakehouse.rollback_revision_v4",
                "--execution-id", execution_id,
                "--commit",
            ],
            input=(
                reviewer + "\n"
                + reason + "\n"
                + "ROLLBACK DEMO\n"
            ),
            text=True,
            cwd=ROOT,
            check=True,
        )

        rollback = rollback_state(
            engine, execution_id
        )

        require(
            rollback is not None
            and rollback["status"]
            == "PUBLISHED_PENDING_DQ_RECHECK"
            and rollback["reviewer"] == reviewer
            and rollback["reason"] == reason,
            "Rollback publication not confirmed",
        )

        rollback_id = rollback["rollback_id"]

        subprocess.run(
            [
                sys.executable,
                "-m",
                "lakehouse.run_rollback_recheck_v4",
                "--rollback-id", rollback_id,
            ],
            cwd=ROOT,
            check=True,
        )

        verified = rollback_state(
            engine, execution_id
        )

        require(
            verified is not None
            and verified["rollback_id"] == rollback_id
            and verified["status"] == "VERIFIED",
            "Rollback verification missing",
        )

        print("========== ROLLBACK PIPELINE ==========")
        print("EXECUTION ID:", execution_id)
        print("ROLLBACK ID:", rollback_id)
        print("STATUS: VERIFIED")
        print("SUCCESSOR: USER_DECISION_REQUIRED")
        print("RESULT: SUCCESS")

    finally:

        engine.dispose()


if __name__ == "__main__":
    main()
