#!/usr/bin/env bash
# Run isolated benchmark containers on the selected Docker host.
set -euo pipefail

if (( $# < 2 )); then
    echo "Usage: $0 OUTPUT_DIR conversion|quality|sparse-100k|sparse-1m|sparse-1m-high|sparse-10m|dense-1m|dense-10m [...]" >&2
    exit 2
fi

output=$1
shift
for workload in "$@"; do
    case "$workload" in
        conversion|quality|sparse-100k|sparse-1m|sparse-1m-high|sparse-10m|dense-1m|dense-10m) ;;
        *) echo "Unknown workload: $workload" >&2; exit 2 ;;
    esac
done

mkdir -p "$(dirname "$output")"
mkdir "$output"
run_id="medhq-bench-$(date -u +%Y%m%d%H%M%S)-$$"
database="${run_id}-postgres"
network="${run_id}-network"
worker="${run_id}-worker"
image="${BENCHMARK_IMAGE:-hf-dq-vm:local}"
worker_memory="${BENCHMARK_WORKER_MEMORY:-10g}"
database_memory="${BENCHMARK_POSTGRES_MEMORY:-2g}"
cpu_per_container="${BENCHMARK_CPUS_PER_CONTAINER:-2}"
execution_host="${BENCHMARK_EXECUTION_HOST:-unspecified}"

cleanup() {
    docker rm -fv "$worker" "$database" >/dev/null 2>&1 || true
    docker network rm "$network" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

{
    printf 'execution_host=%s\nutc_start=%s\n' "$execution_host" "$(date -u +%FT%TZ)"
    printf 'worker_memory=%s\npostgres_memory=%s\ncpus_per_container=%s\n' \
        "$worker_memory" "$database_memory" "$cpu_per_container"
    docker info --format 'host={{.Name}} os={{.OperatingSystem}} cpus={{.NCPU}} ram_bytes={{.MemTotal}}'
    docker image inspect --format 'worker_image={{.Id}}' "$image"
    docker image inspect --format 'postgres_image={{.Id}}' postgres:16
    if [[ -r BENCHMARK_SOURCE_REVISION ]]; then
        printf 'checkout_commit=%s\n' "$(cat BENCHMARK_SOURCE_REVISION)"
    else
        printf 'checkout_commit=%s\n' "$(git rev-parse HEAD)"
        git status --short
    fi
} > "$output/environment.txt"

docker network create "$network" >/dev/null
docker run -d --name "$database" --network "$network" --network-alias postgres \
    --cpus "$cpu_per_container" --memory "$database_memory" --shm-size 256m \
    -e POSTGRES_USER=hf -e POSTGRES_PASSWORD=benchmark_local -e POSTGRES_DB=postgres \
    postgres:16 -c shared_buffers=256MB -c work_mem=16MB -c max_wal_size=2GB >/dev/null
ready=false
for attempt in {1..30}; do
    if docker exec "$database" pg_isready -h 127.0.0.1 -U hf -d postgres >/dev/null 2>&1; then
        ready=true
        break
    fi
    sleep 1
done
if [[ $ready == false ]]; then
    docker logs "$database" > "$output/postgres.log" 2>&1
    exit 1
fi

failed=0
for workload in "$@"; do
    case_dir="$output/$workload"
    mkdir "$case_dir"
    case "$workload" in
        conversion)
            command=(python -m benchmark.harmonization.eval_conversion --output /tmp/result/conversion.json)
            ;;
        quality)
            command=(python -m benchmark.eval_quality --output /tmp/result/quality.json)
            ;;
        sparse-*)
            flip_every=20
            case "$workload" in
                sparse-100k) rows=100000 ;;
                sparse-1m) rows=1000000 ;;
                sparse-1m-high) rows=1000000; flip_every=2 ;;
                sparse-10m) rows=10000000 ;;
            esac
            command=(python -m benchmark.eval_e2e --rows "$rows" --flip-every "$flip_every" --output /tmp/result/e2e.json)
            ;;
        dense-*)
            rows=1000000
            if [[ $workload == dense-10m ]]; then rows=10000000; fi
            command=(sh -ec '
                mkdir -p /tmp/result
                for phase in ingest approve_mapping propose approve_corrections review publish cleanup; do
                    printf "\n=== %s ===\n" "$phase"
                    python -m benchmark.pipeline.eval_pipeline "$phase" --case-dir /tmp/result \
                        --n "$1" --scenario gold_positive --synthetic-review --offline \
                        --reviewer benchmark-oracle
                    if [ "$phase" = ingest ]; then
                        rm /tmp/result/source.csv
                    fi
                done
            ' benchmark "$rows")
            ;;
    esac

    echo "Running $workload in $case_dir"
    docker create --name "$worker" --network "$network" --cpus "$cpu_per_container" \
        --memory "$worker_memory" -e POSTGRES_HOST=postgres -e POSTGRES_USER=hf \
        -e POSTGRES_PASSWORD=benchmark_local -e POSTGRES_DB=postgres -e DECISION_BACKEND=heuristic \
        -e LLM_BACKEND=none -e OPENBLAS_NUM_THREADS=1 -e OMP_NUM_THREADS=1 -e MKL_NUM_THREADS=1 \
        "$image" "${command[@]}" >/dev/null
    docker inspect --format '{"memory_bytes":{{.HostConfig.Memory}},"memory_swap_bytes":{{.HostConfig.MemorySwap}},"nano_cpus":{{.HostConfig.NanoCpus}}}' \
        "$worker" > "$case_dir/resource-limits.json"
    code=0
    docker start -a "$worker" > "$case_dir/worker.log" 2>&1 || code=$?
    printf '%s\n' "$code" > "$case_dir/exit-code"
    docker inspect --format '{{json .State}}' "$worker" > "$case_dir/container-state.json"
    if ! docker cp "$worker":/tmp/result/. "$case_dir"; then
        failed=1
    fi
    docker rm -v "$worker" >/dev/null
    if (( code != 0 )); then failed=1; fi
done
docker logs "$database" > "$output/postgres.log" 2>&1
exit "$failed"
