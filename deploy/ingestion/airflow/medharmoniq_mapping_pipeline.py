from datetime import datetime, timezone, timedelta

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator
from _medharmoniq_common import SSH_PREAMBLE, remote_env


STAGES = [('propose_mapping', 'propose_mapping', 2)]


COMMAND = SSH_PREAMBLE + r'''
[[ "$PHASE" == mapping ]]
[[ "$UPLOADED" =~ ^(yes|no)$ ]]
[[ "$MODE" =~ ^(hybrid|heuristic|decision_only|llm_only)$ ]]
[[ "$RATES64" =~ ^[A-Za-z0-9+/=]+$ ]]
[[ "$RECORD_COUNT" =~ ^[1-9][0-9]{0,5}$ ]]
[[ "$SEED" =~ ^[0-9]{1,9}$ ]]
(( RECORD_COUNT <= 100000 ))

STAGE="__STAGE__"
BATCH="$UPLOAD_BATCH"
SOURCE="$UPLOAD_SOURCE"
[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$SOURCE" =~ ^[A-Za-z0-9_-]+$ ]]
PROPOSAL_ID="$(printf '%s' "medharmoniq_ingestion_pipeline:$DAG_RUN_ID:$SOURCE:$BATCH" | sha256sum | cut -c1-32)"
echo "RESULT: B2_DAG_REVISION=mapping-b24"
echo "BATCH: $BATCH"
echo "SOURCE: $SOURCE"
echo "PROPOSAL ID: $PROPOSAL_ID"
mh_remote_exec "src/lakehouse/ingestion_remote.sh" \
    "$STAGE" "$BATCH" "$RECORD_COUNT" "$SEED" \
    uploaded "$MODE" "$RATES64" yes "$SOURCE" "$PROPOSAL_ID"
'''


with DAG(
    dag_id="medharmoniq_mapping_pipeline",
    description="Mapping proposal publication",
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
            env=remote_env({
                "DAG_RUN_ID": "{{ run_id }}",
                "RECORD_COUNT": "{{ dag_run.conf.get('n', 10000) }}",
                "SEED": "{{ dag_run.conf.get('seed', 44) }}",
                "PRESET": "{{ dag_run.conf.get('preset', 'vn_hospital') }}",
                "MODE": "{{ dag_run.conf.get('mode', 'heuristic') }}",
                "RATES64": "{{ dag_run.conf.get('rates64', 'bnVsbA==') }}",
                "UPLOADED": "{{ 'yes' if dag_run.conf.get('uploaded') is sameas true else 'no' }}",
                "PHASE": "{{ dag_run.conf.get('phase', 'mapping') }}",
                "UPLOAD_BATCH": "{{ dag_run.conf.get('batch_id', '') }}",
                "UPLOAD_SOURCE": "{{ dag_run.conf.get('source', '') }}",
            }),
            append_env=True,
            trigger_rule="all_success",
            skip_on_exit_code=None,
            do_xcom_push=False,
            retries=retries,
            retry_delay=timedelta(seconds=30),
        )

        if previous is not None:
            previous >> current

        previous = current
