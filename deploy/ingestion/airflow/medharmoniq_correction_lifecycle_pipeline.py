"""Coordinate correction execution, rollback and successor runs."""

from datetime import datetime, timedelta, timezone

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator


COMMAND = r"""
set -euo pipefail

printf '%s' "$LIFECYCLE_REQUEST" |
ssh \
    -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    ngocphu@192.168.1.186 \
    'bash ~/bigdata-hf-dq/src/lakehouse/correction_lifecycle_remote_v4.sh'
"""


with DAG(
    dag_id="medharmoniq_correction_lifecycle_pipeline",
    description="Execute, verify, rollback or continue correction",
    start_date=datetime(
        2026, 1, 1, tzinfo=timezone.utc
    ),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["medharmoniq", "correction", "v4"],
) as dag:

    lifecycle = BashOperator(
        task_id="run_correction_lifecycle",
        bash_command=COMMAND,
        env={
            "LIFECYCLE_REQUEST":
                "{{ dag_run.conf | tojson }}",
        },
        append_env=True,
        retries=0,
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=False,
    )


    serving = BashOperator(
        task_id="sync_verified_dq_serving",
        bash_command=COMMAND.replace(
            "~/bigdata-hf-dq/src/lakehouse/correction_lifecycle_remote_v4.sh",
            "~/bigdata-hf-dq-v9/src/lakehouse/correction_serving_remote_v4.sh",
        ),
        env={
            "LIFECYCLE_REQUEST":
                "{{ dag_run.conf | tojson }}",
        },
        append_env=True,
        retries=1,
        retry_delay=timedelta(seconds=30),
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=1),
        do_xcom_push=False,
    )

    lifecycle >> serving
