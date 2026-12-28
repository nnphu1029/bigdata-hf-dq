#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."

set -a
source "$HOME/.config/medharmoniq/s3.env"
source "$HOME/.config/medharmoniq/metadata.env"
set +a

export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1

REQUEST="$(cat)"
export REQUEST

ARGS="$("$HOME/.venvs/medharmoniq-api/bin/python" - <<'INNER'
import json
import os
import re

from sqlalchemy import text
from hf_omop_demo.db import get_engine

request = json.loads(os.environ["REQUEST"])

mode = request["mode"]

if mode == "successor":
    print("SKIP")
    raise SystemExit(0)

if mode == "rollback":
    execution_id = request["execution_id"]

    if not re.fullmatch(r"[a-f0-9]{32}", execution_id):
        raise ValueError("Invalid execution ID")

    import sys
    from contextlib import redirect_stdout
    from lakehouse.bronze_reader import get_s3_client
    from lakehouse.recheck_results_v4 import read_verified_rollback

    engine = get_engine()
    s3 = get_s3_client()

    try:
        with engine.connect() as conn, redirect_stdout(sys.stderr):
            result = read_verified_rollback(
                conn, s3, execution_id
            )

        partial = result["after"]["partial"]

        if type(partial) is not bool:
            raise ValueError("Invalid rollback publication policy")

    finally:
        s3.close()
        engine.dispose()

    print(
        "--rollback-execution-id",
        execution_id,
        "yes" if partial else "no",
    )
    raise SystemExit(0)

if mode != "execute":
    raise ValueError("Unsupported lifecycle mode")

run_id = request["correction_run_id"]
partial = request.get("allow_partial", False)

if not re.fullmatch(r"[a-f0-9]{32}", run_id):
    raise ValueError("Invalid correction run ID")

if type(partial) is not bool:
    raise ValueError("Invalid partial policy")

engine = get_engine()

try:
    with engine.connect() as conn:
        execution_id = conn.execute(text("""
            SELECT e.execution_id
            FROM analytics.lakehouse_execution_v4 e
            JOIN analytics.lakehouse_recheck_v4 r
              ON r.execution_id = e.execution_id
            WHERE e.correction_run_id = :run_id
              AND e.status = 'APPLIED'
        """), {"run_id": run_id}).scalar_one()
finally:
    engine.dispose()

if not re.fullmatch(r"[a-f0-9]{32}", execution_id):
    raise ValueError("Invalid execution ID")

print("--execution-id", execution_id, "yes" if partial else "no")
INNER
)"

if [[ "$ARGS" == "SKIP" ]]; then
    echo "Serving synchronization not required for this mode"
    exit 0
fi

read -r MODE_FLAG EXECUTION_ID PARTIAL <<< "$ARGS"

echo "Synchronizing verified execution: $EXECUTION_ID"

exec bash src/lakehouse/dq_serving_remote_v4.sh \
    "$MODE_FLAG" "$EXECUTION_ID" "$PARTIAL"
