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
[[ "$CORRECTION_RUN" =~ ^[a-f0-9]{32}$ ]]
[[ "$PARTIAL" =~ ^(yes|no)$ ]]

ssh -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    ngocphu@192.168.1.186 \
    "bash ~/bigdata-hf-dq/src/lakehouse/correction_remote_v4.sh '$SOURCE' '$BATCH' '$APPROVAL' '$ATTEMPT' '$DQ_RUN' '$CORRECTION_RUN' '$PARTIAL'"
'''


with DAG(
    dag_id="medharmoniq_correction_proposal_pipeline",
    start_date=datetime(
        2026, 1, 1,
        tzinfo=timezone.utc,
    ),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=[
        "medharmoniq",
        "correction",
        "human-in-the-loop",
        "silver",
        "spark",
    ],
) as dag:

    BashOperator(
        task_id="prepare_generate_publish_register",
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
            "CORRECTION_RUN":
                "{{ dag_run.conf.get('correction_run_id', '') }}",
            "PARTIAL":
                "{{ 'yes' if dag_run.conf.get('allow_partial') is sameas true else 'no' }}",
        },
        append_env=True,
        retries=0,
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=False,
    )
