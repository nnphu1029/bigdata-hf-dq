#!/usr/bin/env bash

set -euo pipefail

[[ $# -eq 7 ]]

SOURCE="$1"
BATCH="$2"
APPROVAL="$3"
ATTEMPT="$4"
DQ_RUN="$5"
CORRECTION_RUN="$6"
PARTIAL="$7"

[[ "$SOURCE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]
[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$APPROVAL" =~ ^[a-f0-9]{32}$ ]]
[[ "$ATTEMPT" =~ ^[a-f0-9]{32}$ ]]
[[ "$DQ_RUN" =~ ^[a-f0-9]{32}$ ]]
[[ "$CORRECTION_RUN" =~ ^[a-f0-9]{32}$ ]]
[[ "$PARTIAL" =~ ^(yes|no)$ ]]

cd "$(dirname "$0")/../.."

source "$HOME/.venvs/medharmoniq-ml/bin/activate"
source "$HOME/.config/medharmoniq/s3.env"
source "$HOME/.config/medharmoniq/metadata.env"

export MEDHARMONIQ_NONINTERACTIVE=1
export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1

# Serialize correction pipeline operations.
exec 9>"$HOME/.medharmoniq-correction.lock"

flock -n 9 || {
    echo "Another correction pipeline is running" >&2
    exit 1
}

ARGS=(
    --source "$SOURCE"
    --batch-id "$BATCH"
    --approval-id "$APPROVAL"
    --attempt-id "$ATTEMPT"
    --dq-run-id "$DQ_RUN"
    --correction-run-id "$CORRECTION_RUN"
)

if [[ "$PARTIAL" == "yes" ]]; then
    ARGS+=(--allow-partial)
fi

python -m lakehouse.run_initial_correction_v4 \
    "${ARGS[@]}"
