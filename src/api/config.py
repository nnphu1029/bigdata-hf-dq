from functools import lru_cache
from pathlib import Path
import stat

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    SecretStr,
)
from dotenv import dotenv_values


AIRFLOW_CONFIG_PATH = (
    Path.home() / ".config/medharmoniq/airflow.env"
)


class AirflowSettings(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        hide_input_in_errors=True,
    )

    base_url: HttpUrl
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1)

    connect_timeout: float = Field(default=5, gt=0, le=60)
    read_timeout: float = Field(default=15, gt=0, le=120)

    token_refresh_margin: int = Field(
        default=300,
        ge=0,
        le=3600,
    )

    @property
    def api_url(self) -> str:
        return str(self.base_url).rstrip("/") + "/api/v2"

    @property
    def token_url(self) -> str:
        return str(self.base_url).rstrip("/") + "/auth/token"


@lru_cache(maxsize=1)
def get_airflow_settings() -> AirflowSettings:
    path = AIRFLOW_CONFIG_PATH

    if not path.is_file() or path.is_symlink():
        raise RuntimeError(
            "Airflow configuration file is missing or invalid"
        )

    mode = stat.S_IMODE(path.stat().st_mode)

    if mode != 0o600:
        raise PermissionError(
            "Airflow configuration must have permission 600"
        )

    config = dotenv_values(path, interpolate=False)

    return AirflowSettings(
        base_url=config.get("AIRFLOW_BASE_URL"),
        username=config.get("AIRFLOW_USERNAME"),
        password=config.get("AIRFLOW_PASSWORD"),
        connect_timeout=config.get(
            "AIRFLOW_CONNECT_TIMEOUT", "5"
        ),
        read_timeout=config.get(
            "AIRFLOW_READ_TIMEOUT", "15"
        ),
        token_refresh_margin=config.get(
            "AIRFLOW_TOKEN_REFRESH_MARGIN", "300"
        ),
    )
