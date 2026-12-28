#!/usr/bin/env bash

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

if [[ $# -lt 4 || $# -gt 6 ]]; then
    echo "Usage: $0 SOURCE BATCH_ID APPROVAL_ID ATTEMPT_ID [DQ_RUN_ID] [--allow-partial]"
    exit 2
fi

SOURCE="$1"
BATCH_ID="$2"
APPROVAL_ID="$3"
ATTEMPT_ID="$4"

shift 4

DQ_RUN_ID=""
ALLOW_PARTIAL="false"

for ARG in "$@"; do
    if [[ "$ARG" == "--allow-partial" ]]; then
        ALLOW_PARTIAL="true"
    elif [[ -z "$DQ_RUN_ID" ]]; then
        DQ_RUN_ID="$ARG"
    else
        echo "Unexpected argument: $ARG"
        exit 2
    fi
done

if [[ -z "$DQ_RUN_ID" ]]; then
    DQ_RUN_ID="$(python -c 'import uuid; print(uuid.uuid4().hex)')"
fi

source "$HOME/.config/medharmoniq/s3.env"

TMP="$(mktemp -d /tmp/medharmoniq-plan.XXXXXXXX)"
trap 'rm -rf "$TMP"' EXIT

export MEDHARMONIQ_PLAN_FILE="$TMP/plan.json"
export MEDHARMONIQ_ENABLE_IF=1

export SOURCE BATCH_ID APPROVAL_ID ATTEMPT_ID
export DQ_RUN_ID ALLOW_PARTIAL

echo "========== DQ PIPELINE =========="
echo "SOURCE: $SOURCE"
echo "BATCH ID: $BATCH_ID"
echo "APPROVAL ID: $APPROVAL_ID"
echo "ATTEMPT ID: $ATTEMPT_ID"
echo "DQ RUN ID: $DQ_RUN_ID"

PYTHONPATH=src python - <<'PY'
import os
import json
from pathlib import Path

from lakehouse.bronze_reader import get_s3_client
from lakehouse.dq_reader import DQReader

s3 = get_s3_client()

try:
    reader = DQReader(
        s3=s3,
        source=os.environ["SOURCE"],
        batch_id=os.environ["BATCH_ID"],
        approval_id=os.environ["APPROVAL_ID"],
        attempt_id=os.environ["ATTEMPT_ID"],
        dq_run_id=os.environ["DQ_RUN_ID"],
        allow_partial=(
            os.environ["ALLOW_PARTIAL"] == "true"
        ),
    )

    Path(
        os.environ["MEDHARMONIQ_PLAN_FILE"]
    ).write_text(
        json.dumps(reader.contract),
        encoding="utf-8",
    )

    print("DQ CONTRACT: SUCCESS")
    print("OUTPUT URI:", reader.output_uri)

finally:
    s3.close()
PY

chmod 755 "$TMP"
chmod 644 "$MEDHARMONIQ_PLAN_FILE"

bash src/lakehouse/run_spark.sh \
    run_spark_group.py \
    dq-v4 \
    --plan /execution-plan.json

PUBLICATION_ARGS=(
    --source "$SOURCE"
    --batch-id "$BATCH_ID"
    --approval-id "$APPROVAL_ID"
    --attempt-id "$ATTEMPT_ID"
    --dq-run-id "$DQ_RUN_ID"
)

if [[ "$ALLOW_PARTIAL" == "true" ]]; then
    PUBLICATION_ARGS+=(--allow-partial)
fi

PYTHONPATH=src python \
    -m lakehouse.dq_publication_v4 \
    "${PUBLICATION_ARGS[@]}"

echo "DQ PIPELINE: SUCCESS"
echo "PUBLISHED DQ RUN ID: $DQ_RUN_ID"
