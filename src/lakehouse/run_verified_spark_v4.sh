#!/usr/bin/env bash

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

SOURCE="${1:?Missing source}"
BATCH="${2:?Missing batch ID}"
APPROVAL="${3:?Missing approval ID}"
MODE="${4:-strict}"
JOB="${5:-spark_reader_probe_v4.py}"

case "$JOB" in
    spark_reader_probe_v4.py|spark_person_probe_v4.py|spark_events_probe_v4.py)
        ;;
    *)
        echo "Unsupported V4 job" >&2
        exit 1
        ;;
esac


[[ "$SOURCE" =~ ^[A-Za-z0-9_-]+$ ]]
[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$APPROVAL" =~ ^[a-f0-9]{32}$ ]]
[[ "$MODE" == "strict" || "$MODE" == "partial" ]]

source "$HOME/.venvs/medharmoniq-ml/bin/activate"

set -a
source "$HOME/.config/medharmoniq/s3.env"
set +a

export PYTHONPATH="$ROOT/src"

WORK=$(mktemp -d /tmp/medharmoniq-plan.XXXXXX)

trap 'rm -f "$WORK/plan.json"; rmdir "$WORK"' EXIT

PLAN="$WORK/plan.json"

python - "$SOURCE" "$BATCH" "$APPROVAL" "$MODE" "$PLAN" <<'PY'
import json
import sys
from pathlib import Path

from lakehouse.bronze_reader import get_s3_client
from lakehouse.compile_mapping_plan_v3 import compile_batch
from lakehouse.execution_guard import verify_execution_plan

source, batch, approval, mode, path = sys.argv[1:]

s3 = get_s3_client()

try:
    plan = compile_batch(s3, source, batch, approval)

    verified = verify_execution_plan(
        s3,
        plan,
        source=source,
        batch_id=batch,
        approval_id=approval,
        allow_partial=mode == "partial",
    )

    Path(path).write_text(
        json.dumps(verified, ensure_ascii=False),
        encoding="utf-8",
    )

    print("[PASS] Authoritative execution plan verified")
    print("Status:", verified["status"])

finally:
    s3.close()
PY

# Spark runs under a different container UID.
# The parent temporary directory remains private.
chmod 644 "$PLAN"

MEDHARMONIQ_PLAN_FILE="$PLAN" \
    bash src/lakehouse/run_spark.sh \
        "$JOB" \
        --plan /execution-plan.json

# Recheck the source and approval after the read-only job.
python - "$SOURCE" "$BATCH" "$APPROVAL" "$MODE" "$PLAN" <<'PY'
import json
import sys
from pathlib import Path

from lakehouse.bronze_reader import get_s3_client
from lakehouse.execution_guard import verify_execution_plan

source, batch, approval, mode, path = sys.argv[1:]

s3 = get_s3_client()

try:
    plan = json.loads(Path(path).read_text())

    verify_execution_plan(
        s3,
        plan,
        source=source,
        batch_id=batch,
        approval_id=approval,
        allow_partial=mode == "partial",
    )

    print("[PASS] Post-execution identity verification")

finally:
    s3.close()
PY
