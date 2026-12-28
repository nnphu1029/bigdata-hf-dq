#!/usr/bin/env bash

set -euo pipefail

ROOT="$HOME/bigdata-hf-dq"
ENV_FILE="$HOME/.config/medharmoniq/s3.env"

if [[ ! -r "$ENV_FILE" ]]; then
    echo "S3 environment file unavailable" >&2
    exit 1
fi

METADATA_ENV_FILE="$HOME/.config/medharmoniq/metadata.env"

if [[ ! -r "$METADATA_ENV_FILE" ]]; then
    echo "Metadata environment file unavailable" >&2
    exit 1
fi

set -a
source "$ENV_FILE"
source "$METADATA_ENV_FILE"
set +a

: "${AWS_ACCESS_KEY_ID:?Missing S3 access key}"
: "${AWS_SECRET_ACCESS_KEY:?Missing S3 secret key}"
: "${AWS_DEFAULT_REGION:?Missing AWS region}"
: "${S3_ENDPOINT_URL:?Missing S3 endpoint}"

export PYTHONPATH="$ROOT/src"
export PYTHONUNBUFFERED=1
export PYTHONDONTWRITEBYTECODE=1
export MEDHARMONIQ_ALLOW_REMOTE_AI="${MEDHARMONIQ_ALLOW_REMOTE_AI:-0}"

cd "$ROOT"

exec "$HOME/.venvs/medharmoniq-api/bin/python" \
    -m uvicorn api.main:app \
    --host 127.0.0.1 \
    --port 8000 \
    --workers 1 \
    --timeout-keep-alive 5 \
    --timeout-graceful-shutdown 30
