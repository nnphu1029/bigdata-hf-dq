import base64
import json
import math
import time

from threading import Lock

import httpx

from api.config import AirflowSettings


class AirflowAuthenticationError(RuntimeError):
    pass


class AirflowTokenManager:
    def __init__(
        self,
        http: httpx.Client,
        settings: AirflowSettings,
    ):
        self._http = http
        self._settings = settings

        self._token: str | None = None
        self._refresh_at = 0.0
        self._lock = Lock()

    @staticmethod
    def _expiration(token: str) -> float:
        try:
            parts = token.split(".")

            if len(parts) != 3:
                raise ValueError

            payload = parts[1]
            payload += "=" * (-len(payload) % 4)

            claims = json.loads(
                base64.urlsafe_b64decode(payload)
            )

            exp = claims["exp"]

            if type(exp) not in (int, float):
                raise ValueError

            if not math.isfinite(exp):
                raise ValueError

            return float(exp)

        except Exception:
            raise AirflowAuthenticationError(
                "Invalid Airflow token expiration"
            ) from None

    def _authenticate(self) -> str:
        try:
            response = self._http.post(
                self._settings.token_url,
                json={
                    "username": self._settings.username,
                    "password": (
                        self._settings.password
                        .get_secret_value()
                    ),
                },
            )

        except httpx.RequestError:
            raise AirflowAuthenticationError(
                "Airflow authentication unavailable"
            ) from None

        if response.status_code not in (200, 201):
            raise AirflowAuthenticationError(
                f"Airflow authentication failed: "
                f"HTTP {response.status_code}"
            )

        try:
            token = response.json()["access_token"]

            if not isinstance(token, str) or not token:
                raise ValueError

        except Exception:
            raise AirflowAuthenticationError(
                "Invalid authentication response"
            ) from None

        remaining = self._expiration(token) - time.time()

        if remaining <= 0:
            raise AirflowAuthenticationError(
                "Airflow returned an expired token"
            )

        margin = min(
            self._settings.token_refresh_margin,
            remaining * 0.2,
        )

        self._refresh_at = (
            time.monotonic() + remaining - margin
        )

        self._token = token

        return token

    def get_token(self) -> str:
        with self._lock:
            if (
                self._token is not None
                and time.monotonic() < self._refresh_at
            ):
                return self._token

            return self._authenticate()

    def invalidate(self, rejected_token: str) -> None:
        with self._lock:
            if self._token == rejected_token:
                self._token = None
                self._refresh_at = 0.0

    def clear(self) -> None:
        with self._lock:
            self._token = None
            self._refresh_at = 0.0
