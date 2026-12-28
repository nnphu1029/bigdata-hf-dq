#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")/../.."

[[ $# -eq 0 ]] || {
    echo "Request must be supplied through stdin"
    exit 2
}

source "$HOME/.venvs/medharmoniq-ml/bin/activate"

set -a
source "$HOME/.config/medharmoniq/s3.env"
source "$HOME/.config/medharmoniq/metadata.env"
set +a

export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1
export MEDHARMONIQ_NONINTERACTIVE=1

exec flock -n \
    "$HOME/.medharmoniq-correction.lock" \
    python -m lakehouse.correction_lifecycle_v4
