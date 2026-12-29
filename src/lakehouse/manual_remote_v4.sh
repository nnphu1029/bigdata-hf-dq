#!/usr/bin/env bash
set -euo pipefail

[[ $# -eq 5 ]]

MODE="$1"
RUN="$2"
SELECTION="$3"
CONTEXT="$4"
ISSUE="$5"

[[ "$MODE" =~ ^(candidates|context)$ ]]
[[ "$RUN" =~ ^[a-f0-9]{32}$ ]]
[[ "$SELECTION" =~ ^[a-f0-9]{32}$ ]]

cd "$HOME/bigdata-hf-dq-v9"

source "$HOME/.venvs/medharmoniq-ml/bin/activate"
source "$HOME/.config/medharmoniq/s3.env"
source "$HOME/.config/medharmoniq/metadata.env"

export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1
export MEDHARMONIQ_NONINTERACTIVE=1

exec 9>"$HOME/.medharmoniq-correction.lock"
flock -n 9 || {
    echo "ERROR: Correction pipeline is busy"
    exit 1
}

MANIFEST=$(python - "$RUN" <<'PY'
import sys
from sqlalchemy import text
from hf_omop_demo.db import get_engine
from lakehouse.review_control_v4 import RUN

engine = get_engine()

try:
    with engine.connect() as conn:
        row = conn.execute(text(f"""
            SELECT manifest_key
            FROM {RUN}
            WHERE correction_run_id = :id
              AND status = 'OPEN'
        """), {"id": sys.argv[1]}).scalar_one_or_none()

        if not row or not row.startswith("correction_proposals_v4/"):
            raise RuntimeError("Correction run is not open")

        print(row)
finally:
    engine.dispose()
PY
)

if [[ "$MODE" == "candidates" ]]; then
    python -m lakehouse.run_manual_candidates_v4 \
        --manifest-key "$MANIFEST" \
        --selection-id "$SELECTION"
else
    [[ "$CONTEXT" =~ ^[a-f0-9]{32}$ ]]
    [[ "$ISSUE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]

    PREFIX="${MANIFEST%/manifest.json}"
    PREFIX="${PREFIX#correction_proposals_v4/}"

    python -m lakehouse.manual_submission_v4 \
        --manifest-key "manual_candidates_v4/$PREFIX/selection_id=$SELECTION/manifest.json" \
        --issue-id "$ISSUE" \
        --context-id "$CONTEXT"
fi
