#!/usr/bin/env bash

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

TASK="${1:?Missing task}"
BATCH="${2:?Missing batch ID}"
N="${3:?Missing record count}"
SEED="${4:?Missing seed}"
PRESET="${5:-vn_hospital}"
MODE="${6:-hybrid}"
RATES64="${7:-bnVsbA==}"
UPLOADED="${8:-no}"
SOURCE="${9:-$PRESET}"

[[ "$SOURCE" =~ ^[A-Za-z0-9_-]+$ ]]
[[ "$PRESET" =~ ^(vn_hospital|eu_si_hospital|compact_jsonl|unseen_vn_abbrev|header_blind|uploaded)$ ]]
[[ "$MODE" =~ ^(hybrid|heuristic|decision_only|llm_only)$ ]]
[[ "$RATES64" =~ ^[A-Za-z0-9+/=]+$ ]]
[[ "$UPLOADED" =~ ^(yes|no)$ ]]
RATES="$(printf '%s' "$RATES64" | base64 -d)"


[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$N" =~ ^[1-9][0-9]{0,5}$ ]]
[[ "$SEED" =~ ^[0-9]{1,9}$ ]]

(( N <= 100000 ))

source "$HOME/.config/medharmoniq/s3.env"

echo "TASK: $TASK"
echo "BATCH: $BATCH"
echo "RECORDS: $N"
echo "SEED: $SEED"

case "$TASK" in

    run_ingestion)
        PROPOSAL_ID=""
        PHASE="${11:?Missing phase}"
        [[ "$PHASE" == bronze ]]

        run_stage() {
            local stage="$1"
            local rc
            echo "RESULT B1_STAGE_START stage=$stage"
            if bash "$ROOT/src/lakehouse/ingestion_remote.sh" \
                "$stage" "$BATCH" "$N" "$SEED" \
                "$PRESET" "$MODE" "$RATES64" "$UPLOADED" \
                "$SOURCE" "$PROPOSAL_ID"; then
                echo "PASS B1_STAGE_DONE stage=$stage"
            else
                rc=$?
                echo "ERROR B1_STAGE_FAILED stage=$stage exit=$rc" >&2
                return "$rc"
            fi
        }

        run_stage prepare_landing
        run_stage ingest_landing
        echo "RESULT B1_COMPLETE phase=$PHASE batch=$BATCH"
        ;;

    prepare_landing)
        if [[ "$UPLOADED" == yes ]]; then

            PYTHONPATH=src             "$HOME/.venvs/medharmoniq-api/bin/python"                 - "$SOURCE" "$BATCH" <<'PYCODE'
import sys
from lakehouse import landing

source, batch_id = sys.argv[1:]
s3 = landing.get_s3_client()

manifest = landing.read_manifest(
    s3, source, batch_id
)

print("LANDING SOURCE:", source)
print("LANDING BATCH:", batch_id)
print("LANDING FILES:", manifest["file_count"])
print("LANDING VALIDATION: PASS")
PYCODE

        else
            [[ "$PRESET" != uploaded ]]
            [[ "$SOURCE" == "$PRESET" ]]

            PYTHONPATH=src             "$HOME/.venvs/medharmoniq-generator/bin/python"                 src/lakehouse/generate_landing.py                 --batch-id "$BATCH"                 --n "$N"                 --seed "$SEED"                 --preset "$PRESET"                 --rates "$RATES"
        fi
        ;;

    ingest_landing)
        export MEDHARMONIQ_NONINTERACTIVE=1

        PYTHONPATH=src         "$HOME/.venvs/medharmoniq-api/bin/python"             src/lakehouse/ingest_landing.py             --source "$SOURCE"             --batch-id "$BATCH"
        ;;



    generate)
        if [[ "$UPLOADED" == yes ]]; then
            [[ "$PRESET" == uploaded ]]
            echo "Uploaded Bronze source: $BATCH"
            exit 0
        fi
        [[ "$PRESET" != uploaded ]]
        source "$HOME/.venvs/medharmoniq-generator/bin/activate"

        PYTHONPATH=src python \
            src/lakehouse/generate_bronze.py \
            --batch-id "$BATCH" \
            --n "$N" \
            --seed "$SEED" \
            --preset "$PRESET" --rates "$RATES"
        ;;

    propose_mapping)

        PROPOSAL_ID="${10:-}"

        if [[ ! "$PROPOSAL_ID" =~ ^[a-f0-9]{32}$ ]]; then
            echo "Invalid or missing proposal ID" >&2
            exit 1
        fi

        source "$HOME/.venvs/medharmoniq-ml/bin/activate"

        # Remote AI is disabled unless explicitly enabled
        # by the server administrator.

        export PYTHONPATH="$ROOT/src"

        echo "MAPPING SOURCE: $SOURCE"
        echo "MAPPING BATCH: $BATCH"
        echo "PROPOSAL ID: $PROPOSAL_ID"
        echo "MAPPING MODE: $MODE"

        python "$ROOT/src/lakehouse/propose_batch.py" \
            --source "$SOURCE" \
            --batch-id "$BATCH" \
            --proposal-id "$PROPOSAL_ID" \
            --mode "$MODE" \
            --sample-rows 1000 \
            --recover-incomplete
        ;;

    *)
        echo "Unknown task: $TASK"
        exit 1
        ;;
esac

echo "INGESTION TASK $TASK: SUCCESS"
