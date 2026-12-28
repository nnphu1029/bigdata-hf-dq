"""Coordinate Gold assessment, approval and execution."""

from datetime import datetime, timedelta, timezone

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator

COMMAND = r"""
set -euo pipefail

printf '%s' "$GOLD_REQUEST" |
ssh \
    -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    ngocphu@192.168.1.186 \
    'bash ~/bigdata-hf-dq/src/lakehouse/gold_remote_v4.sh'
"""

with DAG(
    dag_id="medharmoniq_gold_pipeline",
    description="Assess, approve and publish verified Gold",
    start_date=datetime(
        2026, 1, 1, tzinfo=timezone.utc
    ),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["medharmoniq", "gold", "v4"],
) as dag:

    BashOperator(
        task_id="run_gold_pipeline",
        bash_command=COMMAND,
        env={
            "GOLD_REQUEST": "{{ dag_run.conf | tojson }}",
        },
        append_env=True,
        retries=0,
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=False,
    )
