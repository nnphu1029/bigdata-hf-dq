from datetime import datetime, timezone, timedelta

from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator

COMMAND = r"""
set -euo pipefail

[[ "$MODE" =~ ^(candidates|context)$ ]]
[[ "$RUN" =~ ^[a-f0-9]{32}$ ]]
[[ "$SELECTION" =~ ^[a-f0-9]{32}$ ]]
[[ "$CONTEXT" =~ ^[a-f0-9]{32}$ ]]
[[ "$ISSUE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]

ssh -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    ngocphu@192.168.1.186 \
    "bash ~/bigdata-hf-dq-v9/src/lakehouse/manual_remote_v4.sh '$MODE' '$RUN' '$SELECTION' '$CONTEXT' '$ISSUE'"
"""

with DAG(
    dag_id="medharmoniq_manual_review_pipeline",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["medharmoniq", "correction", "manual-review"],
) as dag:

    BashOperator(
        task_id="prepare_manual_review",
        bash_command=COMMAND,
        env={
            "MODE": "{{ dag_run.conf.get('mode', '') }}",
            "RUN": "{{ dag_run.conf.get('correction_run_id', '') }}",
            "SELECTION": "{{ dag_run.conf.get('selection_id', '') }}",
            "CONTEXT": "{{ dag_run.conf.get('context_id', '00000000000000000000000000000000') }}",
            "ISSUE": "{{ dag_run.conf.get('issue_id', 'none') }}",
        },
        append_env=True,
        retries=0,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=False,
    )
