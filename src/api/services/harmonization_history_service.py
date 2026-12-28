"""Recover harmonization execution history from Airflow."""

from api.services.airflow_errors import AirflowResponseError

DAG_ID = "medharmoniq_harmonization_pipeline"
PAGE_SIZE = 100
MAX_PAGES = 100


def list_executions(client, source, batch_id, approval_id):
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

        if not isinstance(rows, list) or not isinstance(total, int):
            raise AirflowResponseError(
                "Invalid execution history response"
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
                or conf.get("approval_id") != approval_id
            ):
                continue

            run_id = row.get("dag_run_id")

            if not run_id or run_id in seen:
                continue

            seen.add(run_id)

            mode = (
                "RESUME_PUBLICATION"
                if conf.get("attempt_id") and conf.get("report_sha")
                else "VALIDATE_EXISTING"
                if conf.get("attempt_id")
                else "NEW_ATTEMPT"
            )

            executions.append({
                "dag_id": DAG_ID,
                "run_id": run_id,
                "state": row["state"],
                "reused": True,
                "execution_mode": mode,
                "status_url": (
                    f"/api/v1/pipelines/harmonization/runs/{run_id}"
                ),
                "allow_partial": conf.get("allow_partial") is True,
                "start_date": row.get("start_date"),
                "end_date": row.get("end_date"),
                "run_after": row.get("run_after"),
            })

        offset += len(rows)

        if offset >= total:
            break

        if not rows:
            raise AirflowResponseError(
                "Incomplete execution history"
            )

    else:
        raise AirflowResponseError(
            "Execution history scan limit exceeded"
        )

    active = [
        run for run in executions
        if run["state"] not in ("success", "failed")
    ]

    return {
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "total": len(executions),
        "active_count": len(active),
        "latest": executions[0] if executions else None,
        "active": active,
        "executions": executions,
    }
