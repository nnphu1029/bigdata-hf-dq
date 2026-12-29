from datetime import datetime, timezone, timedelta

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator


COMMAND = r'''
set -euo pipefail

[[ "$SOURCE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]
[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$APPROVAL" =~ ^[a-f0-9]{32}$ ]]
[[ "$ATTEMPT" =~ ^[a-f0-9]{32}$ ]]
[[ "$DQ_RUN" =~ ^[a-f0-9]{32}$ ]]
[[ "$PARTIAL" =~ ^(yes|no)$ ]]

ssh -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    ngocphu@192.168.1.186 \
    "bash ~/bigdata-hf-dq-v9/src/lakehouse/dq_remote_v4.sh '$SOURCE' '$BATCH' '$APPROVAL' '$ATTEMPT' '$DQ_RUN' '$PARTIAL'"
'''


SERVING_COMMAND = COMMAND.replace(
    "~/bigdata-hf-dq-v9/src/lakehouse/dq_remote_v4.sh",
    "~/bigdata-hf-dq-v9/src/lakehouse/dq_serving_remote_v4.sh",
)


with DAG(
    dag_id="medharmoniq_data_quality_pipeline",
    start_date=datetime(
        2026, 1, 1,
        tzinfo=timezone.utc,
    ),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=[
        "medharmoniq",
        "data-quality",
        "silver",
        "spark",
    ],
) as dag:

    detect_publish = BashOperator(
        task_id="detect_consolidate_validate_publish",
        bash_command=COMMAND,
        env={
            "SOURCE":
                "{{ dag_run.conf.get('source', '') }}",
            "BATCH":
                "{{ dag_run.conf.get('batch_id', '') }}",
            "APPROVAL":
                "{{ dag_run.conf.get('approval_id', '') }}",
            "ATTEMPT":
                "{{ dag_run.conf.get('attempt_id', '') }}",
            "DQ_RUN":
                "{{ dag_run.conf.get('dq_run_id', '') }}",
            "PARTIAL":
                "{{ 'yes' if dag_run.conf.get('allow_partial') is sameas true else 'no' }}",
        },
        append_env=True,
        retries=0,
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=False,
    )


    synchronize_serving = BashOperator(
        task_id="synchronize_serving",
        bash_command=SERVING_COMMAND,
        env=dict(detect_publish.env),
        append_env=True,
        retries=2,
        retry_delay=timedelta(seconds=30),
        skip_on_exit_code=None,
        execution_timeout=timedelta(minutes=30),
        do_xcom_push=False,
        trigger_rule="all_success",
    )

    detect_publish >> synchronize_serving
