import re

from threading import Lock

import httpx

from api.config import (
    AirflowSettings,
    get_airflow_settings,
)

from api.services.airflow_auth import (
    AirflowTokenManager,
)

from api.services.airflow_errors import (
    AirflowConflictError,
    AirflowNotFoundError,
    AirflowResponseError,
    AirflowTimeoutError,
    AirflowUnavailableError,
    AirflowTriggerUncertainError,
    raise_api_error,
)


IDENTIFIER_PATTERN = re.compile(
    r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,249}"
)


def validate_identifier(value: str) -> str:
    if (
        not isinstance(value, str)
        or not IDENTIFIER_PATTERN.fullmatch(value)
    ):
        raise ValueError("Invalid Airflow identifier")

    return value


class AirflowClient:
    def __init__(
        self,
        settings: AirflowSettings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ):
        self.settings = settings or get_airflow_settings()

        self._http = httpx.Client(
            base_url=str(self.settings.base_url),
            timeout=httpx.Timeout(
                connect=self.settings.connect_timeout,
                read=self.settings.read_timeout,
                write=self.settings.read_timeout,
                pool=5.0,
            ),
            limits=httpx.Limits(
                max_connections=8,
                max_keepalive_connections=4,
                keepalive_expiry=30.0,
            ),
            headers={
                "Accept": "application/json",
                "User-Agent": "MedHarmoniQ-API/0.1.0",
            },
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

        self._auth = AirflowTokenManager(
            self._http,
            self.settings,
        )

    @staticmethod
    def _decode_response(response: httpx.Response) -> dict:
        raise_api_error(response.status_code)

        try:
            result = response.json()
        except ValueError:
            raise AirflowResponseError(
                "Invalid Airflow JSON response"
            ) from None

        if not isinstance(result, dict):
            raise AirflowResponseError(
                "Unexpected Airflow response structure"
            )

        return result

    def _send(self, method: str, path: str, **kwargs):
        try:
            return self._http.request(
                method,
                path,
                **kwargs,
            )

        except httpx.TimeoutException:
            raise AirflowTimeoutError(
                "Airflow request timed out"
            ) from None

        except httpx.RequestError:
            raise AirflowUnavailableError(
                "Airflow connection unavailable"
            ) from None

    @staticmethod
    def _requires_token_refresh(
        response: httpx.Response,
    ) -> bool:
        if response.status_code == 401:
            return True

        if response.status_code != 403:
            return False

        try:
            body = response.json()
        except ValueError:
            return False

        return (
            isinstance(body, dict)
            and body.get("detail") == "Invalid JWT token"
        )

    def _authenticated_request(
        self,
        method: str,
        path: str,
        **kwargs,
    ) -> dict:
        if not re.fullmatch(
            r"/api/v2/[A-Za-z0-9_./-]+",
            path,
        ) or any(
            part in ("", ".", "..")
            for part in path[1:].split("/")
        ):
            raise ValueError("Invalid Airflow API path")

        token = self._auth.get_token()

        response = self._send(
            method,
            path,
            headers={
                "Authorization": f"Bearer {token}"
            },
            **kwargs,
        )

        if self._requires_token_refresh(response):
            self._auth.invalidate(token)
            token = self._auth.get_token()

            response = self._send(
                method,
                path,
                headers={
                    "Authorization": f"Bearer {token}"
                },
                **kwargs,
            )

        return self._decode_response(response)

    def get_authenticated(
        self,
        path: str,
        *,
        params: dict | None = None,
    ) -> dict:
        return self._authenticated_request(
            "GET",
            path,
            params=params,
        )

    def get_version(self) -> dict:
        return self._decode_response(
            self._send("GET", "/api/v2/version")
        )

    def get_health(self) -> dict:
        return self._decode_response(
            self._send("GET", "/api/v2/monitor/health")
        )

    def get_dag_run(
        self,
        dag_id: str,
        run_id: str,
    ) -> dict:
        dag_id = validate_identifier(dag_id)
        run_id = validate_identifier(run_id)

        return self.get_authenticated(
            f"/api/v2/dags/{dag_id}/dagRuns/{run_id}"
        )

    @staticmethod
    def _verify_run(
        result: dict,
        dag_id: str,
        run_id: str,
        conf: dict,
    ) -> None:
        if (
            result.get("dag_id") != dag_id
            or result.get("dag_run_id") != run_id
            or result.get("conf") != conf
        ):
            raise AirflowConflictError(
                "DAG Run identity or configuration mismatch"
            )

    def trigger_dag(
        self,
        dag_id: str,
        run_id: str,
        conf: dict,
    ) -> dict:
        dag_id = validate_identifier(dag_id)
        run_id = validate_identifier(run_id)

        if not isinstance(conf, dict):
            raise ValueError("Invalid DAG configuration")

        path = f"/api/v2/dags/{dag_id}/dagRuns"

        try:
            result = self._authenticated_request(
                "POST",
                path,
                json={
                    "dag_run_id": run_id,
                    "logical_date": None,
                    "conf": conf,
                },
            )

        except (
            AirflowConflictError,
            AirflowUnavailableError,
            AirflowResponseError,
        ):
            # Airflow may have accepted the request.
            # Reconcile using the original run ID.
            try:
                result = self.get_dag_run(
                    dag_id,
                    run_id,
                )

            except (
                AirflowNotFoundError,
                AirflowUnavailableError,
                AirflowResponseError,
            ):
                raise AirflowTriggerUncertainError(
                    "Trigger outcome uncertain; "
                    "retry using the same run ID"
                ) from None

            self._verify_run(
                result,
                dag_id,
                run_id,
                conf,
            )

            return {
                "reused": True,
                "run": result,
            }

        self._verify_run(
            result,
            dag_id,
            run_id,
            conf,
        )

        return {
            "reused": False,
            "run": result,
        }

    @property
    def is_closed(self) -> bool:
        return self._http.is_closed

    def close(self) -> None:
        self._auth.clear()
        self._http.close()


_client: AirflowClient | None = None
_client_lock = Lock()


def get_airflow_client() -> AirflowClient:
    global _client

    with _client_lock:
        if _client is None or _client.is_closed:
            _client = AirflowClient()

        return _client


def close_airflow_client() -> None:
    global _client

    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None
