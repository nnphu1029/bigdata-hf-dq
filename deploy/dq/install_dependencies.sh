#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

DEPS="${SPARK_DEPS_DIR:-/data/spark/dependencies}"
IMAGE="${SPARK_IMAGE:-apache/spark:3.5.10-python3}"

sudo mkdir -p "$DEPS/python-ml" "$DEPS/ivy"

sudo docker run --rm \
    --network host \
    --user 0:0 \
    -v "$DEPS/python-ml:/python-deps" \
    -v "$ROOT/deploy/dq/requirements:/requirements:ro" \
    --entrypoint python3 \
    "$IMAGE" \
    -m pip install \
    --disable-pip-version-check \
    --no-cache-dir \
    --target /python-deps \
    -r /requirements/spark-ml.lock.txt

sudo docker run --rm \
    -v "$DEPS/python-ml:/python-deps:ro" \
    -e PYTHONPATH=/python-deps \
    --entrypoint python3 \
    "$IMAGE" \
    -c 'import numpy; assert numpy.__version__ == "1.26.4"; print("NumPy:", numpy.__version__)'

echo "DQ Python dependencies: READY"
echo "Isolation Forest Maven package:"
cat "$ROOT/deploy/dq/requirements/spark-packages.txt"
