"""Route B4 requests without changing legacy idempotency identities."""
from api.services.airflow_errors import AirflowNotFoundError, AirflowConflictError
UNIFIED_DAG = "medharmoniq_correction_pipeline"

def status(client, legacy, run, operation):
    try:
        result = client.get_dag_run(UNIFIED_DAG, run)
    except AirflowNotFoundError:
        return client.get_dag_run(legacy, run)
    if result.get("conf", {}).get("operation") != operation:
        raise AirflowConflictError("Correction operation mismatch")
    return result

def trigger(client, legacy, run, conf, operation):
    try:
        existing = client.get_dag_run(legacy, run)
    except AirflowNotFoundError:
        return client.trigger_dag(UNIFIED_DAG, run, {**conf, "operation": operation})
    if existing.get("conf") != conf or existing.get("dag_id") != legacy or existing.get("dag_run_id") != run:
        raise AirflowConflictError("Legacy correction identity mismatch")
    return {"reused": True, "run": existing}
