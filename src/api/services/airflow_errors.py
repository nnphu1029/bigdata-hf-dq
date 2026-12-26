class AirflowError(RuntimeError):
    pass


class AirflowUnavailableError(AirflowError):
    pass


class AirflowTimeoutError(AirflowUnavailableError):
    pass


class AirflowPermissionError(AirflowError):
    pass


class AirflowNotFoundError(AirflowError):
    pass


class AirflowConflictError(AirflowError):
    pass


class AirflowValidationError(AirflowError):
    pass


class AirflowResponseError(AirflowError):
    pass


class AirflowTriggerUncertainError(AirflowUnavailableError):
    pass


def raise_api_error(status: int) -> None:
    if 200 <= status < 300:
        return

    message = f"Airflow API returned HTTP {status}"

    if status in (401, 403):
        raise AirflowPermissionError(message)

    if status == 404:
        raise AirflowNotFoundError(message)

    if status == 409:
        raise AirflowConflictError(message)

    if status in (400, 422):
        raise AirflowValidationError(message)

    if status in (408, 429) or status >= 500:
        raise AirflowUnavailableError(message)

    raise AirflowResponseError(message)
