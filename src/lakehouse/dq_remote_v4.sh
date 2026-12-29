#!/usr/bin/env bash

set -euo pipefail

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

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

source "$HOME/.venvs/medharmoniq-ml/bin/activate"
source "$HOME/.config/medharmoniq/s3.env"

export MEDHARMONIQ_NONINTERACTIVE=1
export PYTHONPATH="$PWD/src"
export PYTHONUNBUFFERED=1

export SOURCE BATCH APPROVAL ATTEMPT DQ_RUN PARTIAL

# Prevent simultaneous DQ execution on Compute CI.
exec 9>"$HOME/.medharmoniq-dq.lock"
flock -n 9 || {
    echo "Another DQ pipeline is running" >&2
    exit 1
}

STATE="$(python - <<'PY'
import os

from botocore.exceptions import ClientError
from lakehouse.bronze_reader import get_s3_client
from lakehouse.dq_reader import DQReader
from lakehouse.dq_publication_v4 import read_published

identity = {
    "source": os.environ["SOURCE"],
    "batch_id": os.environ["BATCH"],
    "approval_id": os.environ["APPROVAL"],
    "attempt_id": os.environ["ATTEMPT"],
    "dq_run_id": os.environ["DQ_RUN"],
    "allow_partial": os.environ["PARTIAL"] == "yes",
}

s3 = get_s3_client()

try:
    contract = DQReader(
        s3=s3,
        **identity,
    ).contract

    prefix = contract["output_prefix"]
    key = prefix + "/manifest.json"

    try:
        s3.head_object(
            Bucket="silver",
            Key=key,
        )

    except ClientError as exc:
        if exc.response["Error"]["Code"] not in (
            "404", "NoSuchKey", "NotFound"
        ):
            raise

        result = s3.list_objects_v2(
            Bucket="silver",
            Prefix=prefix + "/",
            MaxKeys=1,
        )

        if result.get("KeyCount", 0):
            print("INCOMPLETE")
        else:
            print("NEW")

    else:
        read_published(s3, **identity)
        print("PUBLISHED")

finally:
    s3.close()
PY
)"

case "$STATE" in
    PUBLISHED)
        echo "DQ RUN ALREADY PUBLISHED: $DQ_RUN"
        exit 0
        ;;

    INCOMPLETE)
        echo "Incomplete DQ run exists: $DQ_RUN" >&2
        echo "Submit a new request with a new Idempotency-Key" >&2
        exit 1
        ;;

    NEW)
        echo "Starting new DQ run: $DQ_RUN"
        ;;

    *)
        echo "Unexpected DQ run state: $STATE" >&2
        exit 1
        ;;
esac

ARGS=(
    "$SOURCE"
    "$BATCH"
    "$APPROVAL"
    "$ATTEMPT"
    "$DQ_RUN"
)

if [[ "$PARTIAL" == "yes" ]]; then
    ARGS+=(--allow-partial)
fi

bash src/lakehouse/run_dq_pipeline_v4.sh "${ARGS[@]}"
