from datetime import datetime, timezone, timedelta
from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator

COMMAND = r'''
set -euo pipefail

[[ "$SOURCE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]
[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]
[[ "$APPROVAL" =~ ^[a-f0-9]{32}$ ]]
[[ "$PARTIAL" =~ ^(yes|no)$ ]]
[[ -z "$ATTEMPT" || "$ATTEMPT" =~ ^[a-f0-9]{32}$ ]]
[[ -z "$REPORT" || "$REPORT" =~ ^[a-f0-9]{64}$ ]]
[[ -z "$REPORT" || -n "$ATTEMPT" ]]

ssh -i "$HOME/.ssh/id_ed25519_airflow" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 \
    -o ServerAliveCountMax=3 \
    ngocphu@192.168.1.186 \
    "bash ~/bigdata-hf-dq/src/lakehouse/harmonization_remote_v4.sh '$SOURCE' '$BATCH' '$APPROVAL' '$PARTIAL' '$ATTEMPT' '$REPORT'"
'''

with DAG(
    dag_id="medharmoniq_harmonization_pipeline",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["medharmoniq", "harmonization", "silver"],
) as dag:

    BashOperator(
        task_id="harmonize_validate_publish",
        bash_command=COMMAND,
        env={
            "SOURCE": "{{ dag_run.conf.get('source', '') }}",
            "BATCH": "{{ dag_run.conf.get('batch_id', '') }}",
            "APPROVAL": "{{ dag_run.conf.get('approval_id', '') }}",
            "PARTIAL": "{{ 'yes' if dag_run.conf.get('allow_partial') is sameas true else 'no' }}",
            "ATTEMPT": "{{ dag_run.conf.get('attempt_id') or '' }}",
            "REPORT": "{{ dag_run.conf.get('report_sha') or '' }}",
        },
        append_env=True,
        retries=0,
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=True,
    )
