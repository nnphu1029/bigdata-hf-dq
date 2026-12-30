#!/usr/bin/env bash

set -euo pipefail
umask 077

MODE=initial
EXECUTION_ID=""

if [[ $# -eq 3 && (
    "$1" == "--execution-id" ||
    "$1" == "--rollback-execution-id"
) ]]; then
    MODE=recheck
    if [[ "$1" == "--rollback-execution-id" ]]; then
        MODE=rollback
    fi
    EXECUTION_ID="$2"
    PARTIAL="$3"

    [[ "$EXECUTION_ID" =~ ^[a-f0-9]{32}$ ]]
    [[ "$PARTIAL" =~ ^(yes|no)$ ]]

    LOG_ID="$EXECUTION_ID"
else
    [[ $# -eq 6 ]]

    SOURCE="$1"
    BATCH="$2"
    APPROVAL="$3"
    ATTEMPT="$4"
    DQ_RUN="$5"
    PARTIAL="$6"

    [[ "$SOURCE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]
    [[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
    [[ "$APPROVAL" =~ ^[a-f0-9]{32}$ ]]
    [[ "$ATTEMPT" =~ ^[a-f0-9]{32}$ ]]
    [[ "$DQ_RUN" =~ ^[a-f0-9]{32}$ ]]
    [[ "$PARTIAL" =~ ^(yes|no)$ ]]
    LOG_ID="$DQ_RUN"
fi

export MODE EXECUTION_ID

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

set -a
source "$HOME/.config/medharmoniq/s3.env"
source "$HOME/.config/medharmoniq/metadata.env"
set +a

export PYTHONPATH="$ROOT/src"
export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
export MEDHARMONIQ_NONINTERACTIVE=1
export MEDHARMONIQ_ENABLE_JDBC=1
export TZ=UTC

export SOURCE BATCH APPROVAL ATTEMPT DQ_RUN PARTIAL

PY="$HOME/.venvs/medharmoniq-api/bin/python"

LOG_DIR="$HOME/medharmoniq-logs"
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"

LOG="$(mktemp "$LOG_DIR/dq-serving-${LOG_ID}.XXXXXXXX.log")"

# Serialize DQ and Serving execution on Compute CI.
exec 9>"$HOME/.medharmoniq-dq.lock"

echo "Waiting for DQ execution lock..."
flock -w 300 9 || {
    echo "ERROR: DQ execution lock unavailable" >&2
    exit 1
}

TMP="$(mktemp -d /tmp/medharmoniq-plan.XXXXXXXX)"
trap 'rm -rf -- "$TMP"' EXIT

export MEDHARMONIQ_PLAN_FILE="$TMP/plan.json"

echo "=== VERIFY DQ PUBLICATION ==="

"$PY" - <<'PY' | tee "$LOG"
import json
import os

from pathlib import Path

from lakehouse.bronze_reader import get_s3_client
from lakehouse.dq_results_reader_v4 import DQResultsReader
from lakehouse.dq_serving_v4 import verified_serving_replay
from hf_omop_demo.db import get_engine

engine = get_engine()

try:
    s3 = get_s3_client()

    try:
        allow_partial = os.environ["PARTIAL"] == "yes"

        if os.environ["MODE"] == "recheck":
            from lakehouse.recheck_results_v4 import read_verified_recheck

            execution_id = os.environ["EXECUTION_ID"]

            with engine.connect() as conn:
                result = read_verified_recheck(
                    conn, s3, execution_id
                )

            manifest = result["after"]

            if (
                manifest["execution_id"] != execution_id
                or manifest["dq_run_id"] != result["dq_run_id"]
            ):
                raise RuntimeError("Recheck identity mismatch")

        elif os.environ["MODE"] == "rollback":
            from lakehouse.recheck_results_v4 import (
                read_verified_rollback,
            )

            with engine.connect() as conn:
                result = read_verified_rollback(
                    conn, s3, os.environ["EXECUTION_ID"]
                )

            manifest = result["after"]

            if (
                manifest["rollback_id"] != result["rollback_id"]
                or manifest["dq_run_id"] != result["dq_run_id"]
            ):
                raise RuntimeError("Rollback identity mismatch")

        else:
            identity = {
                "source": os.environ["SOURCE"],
                "batch_id": os.environ["BATCH"],
                "approval_id": os.environ["APPROVAL"],
                "attempt_id": os.environ["ATTEMPT"],
                "dq_run_id": os.environ["DQ_RUN"],
            }

            reader = DQResultsReader(
                s3=s3,
                allow_partial=allow_partial,
                **identity,
            )

            manifest = reader.manifest

            for key, value in identity.items():
                if manifest[key] != value:
                    raise RuntimeError("DQ identity mismatch: " + key)

        if manifest["status"] != "PUBLISHED":
            raise RuntimeError("Unverified DQ publication")

        if manifest["partial"] and not allow_partial:
            raise RuntimeError("Partial publication not allowed")

        print("DQ manifest verification: PASS")
        print("DQ RUN:", manifest["dq_run_id"])

    finally:
        s3.close()

    url = engine.url

    if url.host != "127.0.0.1":
        raise RuntimeError(
            "Serving requires loopback PostgreSQL"
        )

    with engine.begin() as conn:
        counts = verified_serving_replay(conn, manifest)
    if counts is not None:
        Path(os.environ["MEDHARMONIQ_PLAN_FILE"]).with_name("reused").touch()
        print("SERVING REUSED:", manifest["dq_run_id"])
        print("SERVING RESULT:", json.dumps({"reused": True, "counts": counts}))
        raise SystemExit(0)

    jdbc = {
        "url": (
            f"jdbc:postgresql://{url.host}:"
            f"{url.port or 5432}/{url.database}"
        ),
        "user": url.username,
        "password": url.password,
    }

    plan = {
        "manifest": manifest,
        "jdbc": jdbc,
    }

    Path(os.environ["MEDHARMONIQ_PLAN_FILE"]).write_text(
        json.dumps(plan, ensure_ascii=False),
        encoding="utf-8",
    )

finally:
    engine.dispose()

print("Serving execution plan: PASS")
PY

if [[ -f "$TMP/reused" ]]; then
    echo "PASS: SERVING SPARK FAST-PATH"
    echo "DQ SERVING REMOTE: SUCCESS"
    echo "Full log: $LOG"
    exit 0
fi

chmod 600 "$MEDHARMONIQ_PLAN_FILE"

# Spark container runs as UID 185.
setfacl -m u:185:--x "$TMP"
setfacl -m u:185:r-- "$MEDHARMONIQ_PLAN_FILE"

echo "=== SERVING SYNCHRONIZATION ==="

if bash src/lakehouse/run_spark.sh run_dq_serving_v4.py \
    2>&1 | tee -a "$LOG" | awk '
    !/^[[:space:]]*([0-9]{2}\/[0-9]{2}\/[0-9]{2}[[:space:]]+[0-9:]+[[:space:]]+)?(INFO|DEBUG|TRACE)[[:space:]:]/ {
        print
        fflush()
    }'
then
    echo "DQ SERVING REMOTE: SUCCESS"
else
    echo "DQ SERVING REMOTE: FAILED" >&2
    echo "Full log: $LOG" >&2
    exit 1
fi

echo "Full log: $LOG"
