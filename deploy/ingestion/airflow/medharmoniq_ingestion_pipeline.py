from datetime import datetime, timezone, timedelta

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator


STAGES = [
    ("prepare_landing", "prepare_landing", 0),
    ("bronze_ingestion", "ingest_landing", 2),
    ("propose_mapping", "propose_mapping", 2),
]


COMMAND = r"""
set -euo pipefail

STAGE="__STAGE__"

[[ "$PHASE" =~ ^(all|bronze|mapping)$ ]]
[[ "$UPLOADED" =~ ^(yes|no)$ ]]
[[ "$MODE" =~ ^(hybrid|heuristic|decision_only|llm_only)$ ]]
[[ "$RATES64" =~ ^[A-Za-z0-9+/=]+$ ]]
[[ "$RECORD_COUNT" =~ ^[1-9][0-9]{0,5}$ ]]
[[ "$SEED" =~ ^[0-9]{1,9}$ ]]

(( RECORD_COUNT <= 100000 ))

if [[ "$PHASE" == mapping ]]; then

    # Mapping-only always uses an existing Bronze batch.
    BATCH="$UPLOAD_BATCH"
    SOURCE="$UPLOAD_SOURCE"
    PRESET=uploaded
    UPLOADED=yes

elif [[ "$UPLOADED" == yes ]]; then

    BATCH="$UPLOAD_BATCH"
    PRESET=uploaded
    SOURCE="$UPLOAD_SOURCE"

else

    [[ "$PRESET" =~ ^(vn_hospital|eu_si_hospital|compact_jsonl|unseen_vn_abbrev|header_blind)$ ]]

    BATCH="$(printf '%s' "ingestion:$DAG_RUN_ID" \
        | sha256sum | cut -c1-32)"

    SOURCE="$PRESET"

fi

[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$SOURCE" =~ ^[A-Za-z0-9_-]+$ ]]

PROPOSAL_ID="$(
    printf '%s' \
        "medharmoniq_ingestion_pipeline:$DAG_RUN_ID:$SOURCE:$BATCH" \
        | sha256sum | cut -c1-32
)"

[[ "$PROPOSAL_ID" =~ ^[a-f0-9]{32}$ ]]

if [[ "$PHASE" == bronze && "$STAGE" == propose_mapping ]]; then

    echo "Mapping skipped: bronze-only execution"
    exit 99

fi

if [[ "$PHASE" == mapping && "$STAGE" != propose_mapping ]]; then

    echo "Stage skipped: mapping-only execution"
    exit 99

fi

echo "STAGE: $STAGE"
echo "BATCH: $BATCH"
echo "SOURCE: $SOURCE"
echo "PHASE: $PHASE"
echo "UPLOADED: $UPLOADED"
echo "MODE: $MODE"
echo "PROPOSAL ID: $PROPOSAL_ID"

ssh -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    ngocphu@192.168.1.186 \
    "bash ~/bigdata-hf-dq/src/lakehouse/ingestion_remote.sh \
    '$STAGE' '$BATCH' '$RECORD_COUNT' '$SEED' \
    '$PRESET' '$MODE' '$RATES64' '$UPLOADED' \
    '$SOURCE' '$PROPOSAL_ID'"
"""


with DAG(
    dag_id="medharmoniq_ingestion_pipeline",
    description=(
        "Landing, multi-format Bronze ingestion "
        "and mapping proposal publication"
    ),
    start_date=datetime(
        2026, 1, 1, tzinfo=timezone.utc
    ),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    max_active_tasks=1,
    tags=[
        "medharmoniq",
        "landing",
        "bronze",
        "mapping",
    ],
    default_args={
        "execution_timeout": timedelta(minutes=45),
    },
) as dag:

    previous = None

    for task_id, stage, retries in STAGES:

        current = BashOperator(
            task_id=task_id,
            bash_command=COMMAND.replace(
                "__STAGE__", stage
            ),
            env={
                "DAG_RUN_ID": "{{ run_id }}",
                "RECORD_COUNT": "{{ dag_run.conf.get('n', 10000) }}",
                "SEED": "{{ dag_run.conf.get('seed', 44) }}",
                "PRESET": "{{ dag_run.conf.get('preset', 'vn_hospital') }}",
                "MODE": "{{ dag_run.conf.get('mode', 'heuristic') }}",
                "RATES64": "{{ dag_run.conf.get('rates64', 'bnVsbA==') }}",
                "UPLOADED": "{{ 'yes' if dag_run.conf.get('uploaded') is sameas true else 'no' }}",
                "PHASE": "{{ dag_run.conf.get('phase', 'all') }}",
                "UPLOAD_BATCH": "{{ dag_run.conf.get('batch_id', '') }}",
                "UPLOAD_SOURCE": "{{ dag_run.conf.get('source', '') }}",
            },
            append_env=True,
            trigger_rule="none_failed",
            skip_on_exit_code=99,
            do_xcom_push=False,
            retries=retries,
            retry_delay=timedelta(seconds=30),
        )

        if previous is not None:
            previous >> current

        previous = current
