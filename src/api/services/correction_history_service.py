"""Read-only discovery of correction proposal executions."""

import re

from api.services.airflow_errors import AirflowResponseError, AirflowNotFoundError
from api.services.correction_dispatch import UNIFIED_DAG

DAG_ID = "medharmoniq_correction_proposal_pipeline"
PAGE_SIZE = 100
MAX_PAGES = 100
TERMINAL_STATES = {"success", "failed"}

HEX_ID = re.compile(r"^[a-f0-9]{32}$")


def list_proposal_runs(client, source, batch_id):
    executions = []
    seen = set()
    for dag_id in (DAG_ID, UNIFIED_DAG):
        try:
            offset = 0

            for _ in range(MAX_PAGES):
                result = client.get_authenticated(
                    f"/api/v2/dags/{dag_id}/dagRuns",
                    params={
                        "limit": PAGE_SIZE,
                        "offset": offset,
                        "order_by": "-run_after",
                    },
                )

                rows = result.get("dag_runs")
                total = result.get("total_entries")

                if not isinstance(rows, list) or type(total) is not int:
                    raise AirflowResponseError(
                        "Invalid correction execution history"
                    )

                for row in rows:
                    if row.get("dag_id") != dag_id:
                        continue

                    conf = row.get("conf") or {}

                    if dag_id == UNIFIED_DAG and (not isinstance(conf, dict) or conf.get("operation") != "proposal"):
                        continue

                    if not isinstance(conf, dict):
                        continue

                    if (
                        conf.get("source") != source
                        or conf.get("batch_id") != batch_id
                    ):
                        continue

                    run_id = row.get("dag_run_id")

                    if not isinstance(run_id, str) or run_id in seen:
                        continue

                    for field in (
                        "approval_id",
                        "attempt_id",
                        "dq_run_id",
                        "correction_run_id",
                    ):
                        value = conf.get(field)

                        if (
                            not isinstance(value, str)
                            or not HEX_ID.fullmatch(value)
                        ):
                            raise AirflowResponseError(
                                "Invalid correction identity"
                            )

                    if type(conf.get("allow_partial")) is not bool:
                        raise AirflowResponseError(
                            "Invalid correction publication policy"
                        )

                    state = row.get("state")

                    if not isinstance(state, str):
                        raise AirflowResponseError(
                            "Invalid correction execution state"
                        )

                    seen.add(run_id)

                    executions.append({
                        "run_id": run_id,
                        "source": source,
                        "batch_id": batch_id,
                        "approval_id": conf["approval_id"],
                        "attempt_id": conf["attempt_id"],
                        "dq_run_id": conf["dq_run_id"],
                        "correction_run_id": conf["correction_run_id"],
                        "allow_partial": conf["allow_partial"],
                        "state": state,
                        "start_date": row.get("start_date"),
                        "end_date": row.get("end_date"),
                    })

                offset += len(rows)

                if offset >= total:
                    break

                if not rows:
                    raise AirflowResponseError(
                        "Incomplete correction execution history"
                    )
            else:
                raise AirflowResponseError(
                    "Correction execution history scan limit exceeded"
                )

        except AirflowNotFoundError:
            if dag_id == UNIFIED_DAG:
                raise

    return {
        "total": len(executions),
        "executions": executions,
        "active": [
            run for run in executions
            if run["state"] not in TERMINAL_STATES
        ],
    }
