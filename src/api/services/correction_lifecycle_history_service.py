"""Read-only discovery of correction lifecycle execution attempts."""

from api.services.airflow_errors import AirflowResponseError, AirflowNotFoundError
from api.services.correction_dispatch import UNIFIED_DAG

DAG_ID = "medharmoniq_correction_lifecycle_pipeline"
PAGE_SIZE = 100
MAX_PAGES = 100
TERMINAL_STATES = {"success", "failed"}


def list_execution_attempts(
    client, correction_run_id, execution_id=None
):
    attempts = []
    seen = set()
    for dag_id in (DAG_ID, UNIFIED_DAG):
        try:
            offset = 0

            for _ in range(MAX_PAGES):

                response = client.get_authenticated(
                    f"/api/v2/dags/{dag_id}/dagRuns",
                    params={
                        "limit": PAGE_SIZE,
                        "offset": offset,
                        "order_by": "-run_after",
                    },
                )

                rows = response.get("dag_runs")
                total = response.get("total_entries")

                if not isinstance(rows, list) or type(total) is not int:
                    raise AirflowResponseError(
                        "Invalid lifecycle history response"
                    )

                for row in rows:

                    if row.get("dag_id") != dag_id:
                        continue

                    conf = row.get("conf") or {}

                    if dag_id == UNIFIED_DAG and (not isinstance(conf, dict) or conf.get("operation") != "lifecycle"):
                        continue

                    if not isinstance(conf, dict):
                        continue

                    mode = conf.get("mode")

                    matches = (
                        mode == "execute"
                        and conf.get("correction_run_id") == correction_run_id
                    ) or (
                        mode in ("rollback", "successor")
                        and execution_id is not None
                        and conf.get("execution_id") == execution_id
                    )

                    if not matches:
                        continue

                    run_id = row.get("dag_run_id")
                    state = row.get("state")
                    partial = conf.get("allow_partial", False)

                    if (
                        not isinstance(run_id, str)
                        or not isinstance(state, str)
                        or type(partial) is not bool
                    ):
                        raise AirflowResponseError(
                            "Invalid lifecycle execution identity"
                        )

                    if run_id in seen:
                        continue

                    seen.add(run_id)

                    attempts.append({
                        "run_id": run_id,
                        "mode": mode,
                        "correction_run_id": correction_run_id,
                        "state": state,
                        "allow_partial": partial,
                        "start_date": row.get("start_date"),
                        "end_date": row.get("end_date"),
                    })

                offset += len(rows)

                if offset >= total:
                    break

                if not rows:
                    raise AirflowResponseError(
                        "Incomplete lifecycle execution history"
                    )

            else:
                raise AirflowResponseError(
                    "Lifecycle execution history scan limit exceeded"
                )

        except AirflowNotFoundError:
            if dag_id == UNIFIED_DAG:
                raise

    return {
        "attempts": attempts,
        "active_attempts": [
            run for run in attempts
            if run["state"] not in TERMINAL_STATES
        ],
    }
