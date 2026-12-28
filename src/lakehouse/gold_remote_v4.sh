#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")/../.."

source "$HOME/.venvs/medharmoniq-ml/bin/activate"

set -a
source "$HOME/.config/medharmoniq/s3.env"
source "$HOME/.config/medharmoniq/metadata.env"
set +a

export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1
export MEDHARMONIQ_NONINTERACTIVE=1

exec flock -w 60 \
    "$HOME/.medharmoniq-correction.lock" \
    python -m lakehouse.gold_dispatch_v4
