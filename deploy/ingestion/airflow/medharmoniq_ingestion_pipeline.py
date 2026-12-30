import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator


sys.path.insert(0, str(Path(__file__).resolve().parent))
from _medharmoniq_common import SSH_PREAMBLE, remote_env

COMMAND = SSH_PREAMBLE + r"""

STAGE="run_ingestion"
[[ "$PHASE" == bronze ]]

[[ "$UPLOADED" =~ ^(yes|no)$ ]]
[[ "$MODE" =~ ^(hybrid|heuristic|decision_only|llm_only)$ ]]
[[ "$RATES64" =~ ^[A-Za-z0-9+/=]+$ ]]
[[ "$RECORD_COUNT" =~ ^[1-9][0-9]{0,5}$ ]]
[[ "$SEED" =~ ^[0-9]{1,9}$ ]]

(( RECORD_COUNT <= 100000 ))

if [[ "$UPLOADED" == yes ]]; then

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

echo "STAGE: $STAGE"
echo "BATCH: $BATCH"
echo "SOURCE: $SOURCE"
echo "PHASE: $PHASE"
echo "UPLOADED: $UPLOADED"
echo "MODE: $MODE"
mh_remote_exec "src/lakehouse/ingestion_remote.sh" \
    "$STAGE" "$BATCH" "$RECORD_COUNT" "$SEED" \
    "$PRESET" "$MODE" "$RATES64" "$UPLOADED" \
    "$SOURCE" "" "$PHASE"
"""


with DAG(
    dag_id="medharmoniq_ingestion_pipeline",
    description=(
        "Landing, multi-format Bronze ingestion "
        "and Bronze publication"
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
    ],
    default_args={
        "execution_timeout": timedelta(minutes=90),
    },
) as dag:

    BashOperator(
        task_id="run_ingestion",
        bash_command=COMMAND,
        env=remote_env({
            "DAG_RUN_ID": "{{ run_id }}",
            "RECORD_COUNT": "{{ dag_run.conf.get('n', 10000) }}",
            "SEED": "{{ dag_run.conf.get('seed', 44) }}",
            "PRESET": "{{ dag_run.conf.get('preset', 'vn_hospital') }}",
            "MODE": "{{ dag_run.conf.get('mode', 'heuristic') }}",
            "RATES64": "{{ dag_run.conf.get('rates64', 'bnVsbA==') }}",
            "UPLOADED": "{{ 'yes' if dag_run.conf.get('uploaded') is sameas true else 'no' }}",
            "PHASE": "{{ dag_run.conf.get('phase', 'bronze') }}",
            "UPLOAD_BATCH": "{{ dag_run.conf.get('batch_id', '') }}",
            "UPLOAD_SOURCE": "{{ dag_run.conf.get('source', '') }}",
        }),
        append_env=True,
        do_xcom_push=False,
        retries=1,
        retry_delay=timedelta(seconds=30),
    )
