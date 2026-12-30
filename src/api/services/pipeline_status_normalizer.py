from datetime import datetime, timezone

from pydantic import ValidationError

from api.schemas import (
    PipelineTaskStatus,
    PipelineProgress,
    PipelineStatusResponse,
)

from api.services.airflow_errors import (
    AirflowResponseError,
)

from api.services.pipeline_status_service import (
    PipelineSnapshot,
    TASK_ORDER,
    REQUIRED_TASKS,
)


STATE_MAP = {
    None: "pending",
    "none": "pending",
    "scheduled": "pending",
    "queued": "queued",
    "running": "running",
    "success": "success",
    "failed": "failed",
    "up_for_retry": "retrying",
    "up_for_reschedule": "pending",
    "deferred": "pending",
    "skipped": "skipped",
    "upstream_failed": "blocked",
    "restarting": "retrying",
    "removed": "blocked",
}

TERMINAL_RUN_STATES = frozenset({
    "success",
    "failed",
})

ACTIVE_POLL_SECONDS = 5
QUEUED_POLL_SECONDS = 3


def normalize_state(raw_state):
    if raw_state is not None and not isinstance(
        raw_state, str
    ):
        raise AirflowResponseError(
            "Invalid Airflow state"
        )

    return STATE_MAP.get(
        raw_state,
        "unknown",
    )


def parse_datetime(value):
    if value is None:
        return None

    try:
        if isinstance(value, datetime):
            result = value

        elif isinstance(value, str):
            result = datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )

        else:
            raise ValueError("Invalid datetime")

        if result.utcoffset() is None:
            raise ValueError("Missing timezone")

        return result.astimezone(timezone.utc)

    except (ValueError, TypeError, OverflowError):
        raise AirflowResponseError(
            "Invalid Airflow timestamp"
        ) from None


def elapsed_seconds(start, end):
    if start is None or end is None:
        return None

    elapsed = (end - start).total_seconds()

    if elapsed < 0:
        return None

    return elapsed


def normalize_tasks(
    snapshot: PipelineSnapshot,
) -> list[PipelineTaskStatus]:

    required = REQUIRED_TASKS[
        snapshot.request.phase
    ]

    task_order = TASK_ORDER
    if "run_ingestion" in snapshot.tasks:
        task_order = ("run_ingestion",)
        required = frozenset(task_order)

    tasks = []

    for task_id in task_order:
        if task_id not in required:
            continue


        raw = snapshot.tasks.get(
            task_id, {}
        )

        raw_state = raw.get("state")

        state = normalize_state(
            raw_state
        )

        is_required = task_id in required

        start = parse_datetime(
            raw.get("start_date")
        )

        end = parse_datetime(
            raw.get("end_date")
        )

        duration = raw.get("duration")

        if duration is None:
            duration = elapsed_seconds(
                start, end
            )

        tasks.append(
            PipelineTaskStatus(
                task_id=task_id,
                state=state,
                raw_state=raw_state,
                required=is_required,
                expected_skip=(
                    not is_required
                    and state == "skipped"
                ),
                start_date=start,
                end_date=end,
                duration_seconds=duration,
                try_number=raw.get("try_number"),
                max_tries=raw.get("max_tries"),
            )
        )

    return tasks


def calculate_progress(
    tasks: list[PipelineTaskStatus],
) -> PipelineProgress:

    required = [
        task for task in tasks
        if task.required
    ]

    completed = sum(
        task.state == "success"
        for task in required
    )

    failed = sum(
        task.state in {"failed", "blocked"}
        for task in required
    )

    skipped = sum(
        task.state == "skipped"
        for task in tasks
    )

    unexpected_skipped = sum(
        task.state == "skipped"
        for task in required
    )

    return PipelineProgress(
        total_tasks=len(tasks),
        required_tasks=len(required),
        completed_tasks=completed,
        failed_tasks=failed,
        skipped_tasks=skipped,
        unexpected_skipped_tasks=unexpected_skipped,
        percent=round(
            completed / len(required) * 100,
            2,
        ),
    )


def build_pipeline_status(
    snapshot: PipelineSnapshot,
) -> PipelineStatusResponse:

    try:
        tasks = normalize_tasks(snapshot)

        progress = calculate_progress(tasks)

        run = snapshot.run

        raw_state = run.get("state")

        state = normalize_state(
            raw_state
        )

        terminal = (
            raw_state in TERMINAL_RUN_STATES
        )

        # Airflow can report success even when
        # a required task was unexpectedly skipped.
        if raw_state == "success":

            if (
                progress.failed_tasks > 0
                or progress.unexpected_skipped_tasks > 0
            ):
                state = "failed"

            elif progress.percent != 100:
                # DAG and task metadata are fetched
                # separately. Wait for a consistent
                # observation instead of reporting
                # premature success.
                state = "unknown"
                terminal = False

            elif any(
                not task.required
                and task.state != "skipped"
                for task in tasks
            ):
                state = "unknown"
                terminal = False

        queued = parse_datetime(
            run.get("queued_at")
        )

        start = parse_datetime(
            run.get("start_date")
        )

        end = parse_datetime(
            run.get("end_date")
        )

        duration = run.get("duration")

        if duration is None:
            duration = elapsed_seconds(
                start, end
            )

        if terminal:
            poll_after = None

        elif state in {"pending", "queued"}:
            poll_after = QUEUED_POLL_SECONDS

        else:
            poll_after = ACTIVE_POLL_SECONDS

        return PipelineStatusResponse(
            dag_id=snapshot.dag_id,
            run_id=snapshot.run_id,
            source=snapshot.source,
            batch_id=snapshot.batch_id,
            proposal_id=snapshot.proposal_id,
            phase=snapshot.request.phase,
            mode=snapshot.request.mode,
            state=state,
            raw_state=raw_state,
            terminal=terminal,
            queued_at=queued,
            start_date=start,
            end_date=end,
            duration_seconds=duration,
            queue_duration_seconds=elapsed_seconds(
                queued, start
            ),
            progress=progress,
            tasks=tasks,
            observed_at=datetime.now(timezone.utc),
            poll_after_seconds=poll_after,
        )

    except ValidationError:
        raise AirflowResponseError(
            "Invalid pipeline status metadata"
        ) from None


def get_pipeline_status(
    dag_id: str,
    run_id: str,
) -> PipelineStatusResponse:
    from api.services.pipeline_status_service import (
        fetch_pipeline_snapshot,
    )

    snapshot = fetch_pipeline_snapshot(
        dag_id,
        run_id,
    )

    return build_pipeline_status(snapshot)
