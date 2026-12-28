"""Recover Data Quality execution history without Spark."""

import re

from api.services.airflow_errors import AirflowResponseError

DAG_ID = "medharmoniq_data_quality_pipeline"
PAGE_SIZE = 100
MAX_PAGES = 100
PREFIX = "/api/v1/pipelines/data-quality"


def list_executions(client, source, batch_id):
    executions = []
    seen = set()
    offset = 0

    for _ in range(MAX_PAGES):
        result = client.get_authenticated(
            f"/api/v2/dags/{DAG_ID}/dagRuns",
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
                "Invalid DQ execution history response"
            )

        for row in rows:
            if row.get("dag_id") != DAG_ID:
                continue

            conf = row.get("conf") or {}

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
                "approval_id", "attempt_id", "dq_run_id"
            ):
                value = conf.get(field)

                if not isinstance(value, str) or not re.fullmatch(
                    r"[a-f0-9]{32}", value
                ):
                    raise AirflowResponseError(
                        "Invalid DQ execution identity"
                    )

            if type(conf.get("allow_partial")) is not bool:
                raise AirflowResponseError(
                    "Invalid DQ publication policy"
                )

            seen.add(run_id)

            executions.append({
                "dag_id": DAG_ID,
                "run_id": run_id,
                "source": source,
                "batch_id": batch_id,
                "approval_id": conf["approval_id"],
                "attempt_id": conf["attempt_id"],
                "dq_run_id": conf["dq_run_id"],
                "allow_partial": conf["allow_partial"],
                "state": row["state"],
                "start_date": row.get("start_date"),
                "end_date": row.get("end_date"),
                "run_after": row.get("run_after"),
                "status_url": f"{PREFIX}/runs/{run_id}",
            })

        offset += len(rows)

        if offset >= total:
            break

        if not rows:
            raise AirflowResponseError(
                "Incomplete DQ execution history"
            )

    else:
        raise AirflowResponseError(
            "DQ execution history scan limit exceeded"
        )

    active = [
        run for run in executions
        if run["state"] not in ("success", "failed")
    ]

    return {
        "source": source,
        "batch_id": batch_id,
        "total": len(executions),
        "active_count": len(active),
        "active": active,
        "latest": executions[0] if executions else None,
        "executions": executions,
    }
