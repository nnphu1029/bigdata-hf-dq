#!/usr/bin/env bash

set -eo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"

JOB="${1:?Specify Python job}"
shift

source "$HOME/.config/medharmoniq/s3.env"

DEPENDENCIES=/data/spark/dependencies

SUDO_FLAGS=()

PLAN_MOUNT=()

if [[ -n "${MEDHARMONIQ_PLAN_FILE:-}" ]]; then

    if [[ ! "$MEDHARMONIQ_PLAN_FILE" =~ ^/tmp/medharmoniq-plan\.[A-Za-z0-9_]+/plan\.json$ ]]; then
        echo "ERROR: Invalid execution plan path" >&2
        exit 1
    fi

    if [[ ! -f "$MEDHARMONIQ_PLAN_FILE" || -L "$MEDHARMONIQ_PLAN_FILE" ]]; then
        echo "ERROR: Missing or unsafe execution plan file" >&2
        exit 1
    fi

    echo "[PASS] Execution plan mount validated"

    PLAN_MOUNT=(
        -v "$MEDHARMONIQ_PLAN_FILE:/execution-plan.json:ro"
    )
fi


if [[ "${MEDHARMONIQ_NONINTERACTIVE:-0}" == "1" ]]; then
    SUDO_FLAGS+=(-n)
fi

if [[ ! -d "$DEPENDENCIES" ]]; then
    echo "ERROR: Spark dependencies not found" >&2
    exit 1
fi

JARS=(
    com.amazonaws_aws-java-sdk-bundle-1.12.262.jar
    org.apache.hadoop_hadoop-aws-3.3.4.jar
    io.delta_delta-spark_2.12-3.3.2.jar
    io.delta_delta-storage-3.3.2.jar
    org.wildfly.openssl_wildfly-openssl-1.0.7.Final.jar
)

ML_PACKAGES=()
ML_PYTHON_MOUNT=()

if [[ "${MEDHARMONIQ_ENABLE_IF:-0}" == "1" ]]; then
    ML_PACKAGES=(
        --packages
        com.linkedin.isolation-forest:isolation-forest_3.5.0_2.12:3.0.6
        --repositories
        https://repo.maven.apache.org/maven2
        --conf
        spark.jars.ivy=/ivy-cache
    )

    PY_DEPS="$DEPENDENCIES/python-ml"

    if [[ ! -d "$PY_DEPS/numpy" ]]; then
        echo "ERROR: NumPy dependency missing" >&2
        exit 1
    fi

    ML_PYTHON_MOUNT=(
        -v "$PY_DEPS:/python-deps:ro"
        -v "$DEPENDENCIES/ivy:/ivy-cache"
        -e PYTHONPATH=/python-deps
    )

    echo "[PASS] Distributed Isolation Forest enabled"
fi

# Optional PostgreSQL JDBC support for serving jobs.
if [[ "${MEDHARMONIQ_ENABLE_JDBC:-0}" == "1" ]]; then
    JARS+=(postgresql-42.7.8.jar)
fi

CLASSPATH=""

for jar in "${JARS[@]}"; do
    if [[ ! -r "$DEPENDENCIES/$jar" ]]; then
        echo "ERROR: Missing dependency $jar" >&2
        exit 1
    fi

    CLASSPATH="${CLASSPATH:+$CLASSPATH:}/spark-dependencies/$jar"
done

sudo "${SUDO_FLAGS[@]}" \
  --preserve-env=AWS_ACCESS_KEY_ID,AWS_SECRET_ACCESS_KEY,S3_ENDPOINT_URL \
docker run --rm \
  --network host \
  -e SPARK_LOCAL_IP=192.168.1.186 \
  -e AWS_ACCESS_KEY_ID \
  -e AWS_SECRET_ACCESS_KEY \
  -e S3_ENDPOINT_URL \
  -v "$ROOT/src/lakehouse:/jobs:ro" \
  -v "$DEPENDENCIES:/spark-dependencies:ro" \
  "${ML_PYTHON_MOUNT[@]}" \
  "${PLAN_MOUNT[@]}" \
  --entrypoint /opt/spark/bin/spark-submit \
  apache/spark:3.5.10-python3 \
  --master spark://192.168.1.186:7077 \
  --deploy-mode client \
  --driver-memory "${SPARK_DRIVER_MEMORY:-2g}" \
  --executor-memory "${SPARK_EXECUTOR_MEMORY:-2g}" \
  --executor-cores "${SPARK_EXECUTOR_CORES:-2}" \
  --total-executor-cores "${SPARK_TOTAL_EXECUTOR_CORES:-8}" \
  --driver-class-path "$CLASSPATH" \
  --conf "spark.executor.extraClassPath=$CLASSPATH" \
  --conf spark.driver.host=192.168.1.186 \
  --conf spark.driver.bindAddress=192.168.1.186 \
  "${ML_PACKAGES[@]}" \
  "/jobs/$JOB" "$@"
