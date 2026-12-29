"""Unified B4 pipeline with minimal scheduler overhead."""

from datetime import datetime, timezone, timedelta
from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator

COMMAND = 'set -euo pipefail\ncase "$OPERATION" in\nproposal)\n\nset -euo pipefail\n\n[[ "$SOURCE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]\n[[ "$BATCH" =~ ^[a-f0-9]{32}$ ]]\n[[ "$APPROVAL" =~ ^[a-f0-9]{32}$ ]]\n[[ "$ATTEMPT" =~ ^[a-f0-9]{32}$ ]]\n[[ "$DQ_RUN" =~ ^[a-f0-9]{32}$ ]]\n[[ "$CORRECTION_RUN" =~ ^[a-f0-9]{32}$ ]]\n[[ "$PARTIAL" =~ ^(yes|no)$ ]]\n\nssh -i "$HOME/.ssh/id_ed25519_airflow" \\\n    -o BatchMode=yes \\\n    -o IdentitiesOnly=yes \\\n    -o StrictHostKeyChecking=yes \\\n    -o ConnectTimeout=15 \\\n    -o ServerAliveInterval=30 \\\n    -o ServerAliveCountMax=3 \\\n    ngocphu@192.168.1.186 \\\n    "bash ~/bigdata-hf-dq-v9/src/lakehouse/correction_remote_v4.sh \'$SOURCE\' \'$BATCH\' \'$APPROVAL\' \'$ATTEMPT\' \'$DQ_RUN\' \'$CORRECTION_RUN\' \'$PARTIAL\'"\n\n;;\nlifecycle)\n\nLIFECYCLE_REQUEST=$(printf \'%s\' "$LIFECYCLE_REQUEST" |\n    python3 -c \'import json,sys; x=json.load(sys.stdin); x.pop("operation",None); print(json.dumps(x))\')\n\nset -euo pipefail\n\nprintf \'%s\' "$LIFECYCLE_REQUEST" |\nssh \\\n    -i "$HOME/.ssh/id_ed25519_airflow" \\\n    -o BatchMode=yes \\\n    -o IdentitiesOnly=yes \\\n    -o StrictHostKeyChecking=yes \\\n    -o ConnectTimeout=15 \\\n    -o ServerAliveInterval=30 \\\n    -o ServerAliveCountMax=3 \\\n    ngocphu@192.168.1.186 \\\n    \'bash ~/bigdata-hf-dq-v9/src/lakehouse/correction_lifecycle_remote_v4.sh\'\n\n;;\nmanual)\n\nset -euo pipefail\n\n[[ "$MODE" =~ ^(candidates|context)$ ]]\n[[ "$RUN" =~ ^[a-f0-9]{32}$ ]]\n[[ "$SELECTION" =~ ^[a-f0-9]{32}$ ]]\n[[ "$CONTEXT" =~ ^[a-f0-9]{32}$ ]]\n[[ "$ISSUE" =~ ^[A-Za-z0-9_-]{1,128}$ ]]\n\nssh -i "$HOME/.ssh/id_ed25519_airflow" \\\n    -o BatchMode=yes \\\n    -o IdentitiesOnly=yes \\\n    -o StrictHostKeyChecking=yes \\\n    -o ConnectTimeout=15 \\\n    ngocphu@192.168.1.186 \\\n    "bash ~/bigdata-hf-dq-v9/src/lakehouse/manual_remote_v4.sh \'$MODE\' \'$RUN\' \'$SELECTION\' \'$CONTEXT\' \'$ISSUE\'"\n\n;;\n*) echo "ERROR: Unsupported operation" >&2; exit 1 ;;\nesac\n'
SERVING = 'set -euo pipefail\n[[ "$OPERATION" == "lifecycle" ]] || exit 99\n\nLIFECYCLE_REQUEST=$(printf \'%s\' "$LIFECYCLE_REQUEST" |\n    python3 -c \'import json,sys; x=json.load(sys.stdin); x.pop("operation",None); print(json.dumps(x))\')\n\nset -euo pipefail\n\nprintf \'%s\' "$LIFECYCLE_REQUEST" |\nssh \\\n    -i "$HOME/.ssh/id_ed25519_airflow" \\\n    -o BatchMode=yes \\\n    -o IdentitiesOnly=yes \\\n    -o StrictHostKeyChecking=yes \\\n    -o ConnectTimeout=15 \\\n    -o ServerAliveInterval=30 \\\n    -o ServerAliveCountMax=3 \\\n    ngocphu@192.168.1.186 \\\n    \'bash ~/bigdata-hf-dq-v9/src/lakehouse/correction_serving_remote_v4.sh\'\n'
ENV = {'OPERATION': "{{ dag_run.conf.get('operation', '') }}", 'SOURCE': "{{ dag_run.conf.get('source', '') }}", 'BATCH': "{{ dag_run.conf.get('batch_id', '') }}", 'APPROVAL': "{{ dag_run.conf.get('approval_id', '') }}", 'ATTEMPT': "{{ dag_run.conf.get('attempt_id', '') }}", 'DQ_RUN': "{{ dag_run.conf.get('dq_run_id', '') }}", 'CORRECTION_RUN': "{{ dag_run.conf.get('correction_run_id', '') }}", 'PARTIAL': "{{ 'yes' if dag_run.conf.get('allow_partial') is sameas true else 'no' }}", 'LIFECYCLE_REQUEST': '{{ dag_run.conf | tojson }}', 'MODE': "{{ dag_run.conf.get('mode', '') }}", 'RUN': "{{ dag_run.conf.get('correction_run_id', '') }}", 'SELECTION': "{{ dag_run.conf.get('selection_id', '') }}", 'CONTEXT': "{{ dag_run.conf.get('context_id', '00000000000000000000000000000000') }}", 'ISSUE': "{{ dag_run.conf.get('issue_id', 'none') }}"}

with DAG(
    dag_id="medharmoniq_correction_pipeline",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=None,
    catchup=False,
    max_active_runs=1,
    tags=["medharmoniq", "correction", "spark"],
) as dag:

    correction = BashOperator(
        task_id="run_correction",
        bash_command=COMMAND,
        env=ENV,
        append_env=True,
        retries=0,
        skip_on_exit_code=None,
        execution_timeout=timedelta(hours=2),
        do_xcom_push=False,
    )

    serving = BashOperator(
        task_id="sync_verified_dq_serving",
        bash_command=SERVING,
        env=ENV,
        append_env=True,
        retries=1,
        retry_delay=timedelta(seconds=30),
        skip_on_exit_code=99,
        execution_timeout=timedelta(hours=1),
        do_xcom_push=False,
    )

    correction >> serving
