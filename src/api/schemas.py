import base64
import json
import math
from datetime import datetime

from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)


MappingMode = Literal[
    "heuristic",
    "hybrid",
    "decision_only",
    "llm_only",
]

IngestionPhase = Literal[
    "all",
    "bronze",
    "mapping",
]

GeneratorPreset = Literal[
    "vn_hospital",
    "eu_si_hospital",
    "compact_jsonl",
    "unseen_vn_abbrev",
    "header_blind",
]


GENERATOR_ERROR_TYPES = frozenset(('missing', 'range', 'unit', 'temporal', 'coding', 'outlier', 'duplicate'))


class IngestionRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
    )

    uploaded: bool

    phase: IngestionPhase = "bronze"
    mode: MappingMode = "heuristic"

    source: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )

    batch_id: str | None = Field(
        default=None,
        pattern=r"^[a-f0-9]{32}$",
    )

    preset: GeneratorPreset | None = None

    n: int | None = Field(
        default=None,
        ge=1,
        le=100000,
    )

    seed: int | None = Field(
        default=None,
        ge=0,
        le=999999999,
    )

    rates: dict[str, float] | None = None

    @model_validator(mode="after")
    def validate_ingestion(self):
        if self.rates is not None:
            if self.uploaded:
                raise ValueError(
                    "Error injection requires synthetic data"
                )

            if set(self.rates) - GENERATOR_ERROR_TYPES:
                raise ValueError("Unsupported error type")

            if any(
                not math.isfinite(value)
                or not 0 <= value <= 1
                for value in self.rates.values()
            ):
                raise ValueError("Invalid error rate")

            if math.fsum(self.rates.values()) > 1 + 1e-9:
                raise ValueError("Total error rate exceeds 100%")

        if self.uploaded:
            if self.source is None or self.batch_id is None:
                raise ValueError(
                    "Uploaded data requires source and batch_id"
                )

            if any(
                value is not None
                for value in (
                    self.preset,
                    self.n,
                    self.seed,
                )
            ):
                raise ValueError(
                    "Generator parameters are not allowed "
                    "for uploaded data"
                )

        else:
            if self.phase == "mapping":
                raise ValueError(
                    "Mapping-only requires an existing batch"
                )

            if (
                self.source is not None
                or self.batch_id is not None
            ):
                raise ValueError(
                    "Generator requests cannot specify "
                    "source or batch_id"
                )

        return self

    def to_airflow_conf(self) -> dict:
        conf = {
            "uploaded": self.uploaded,
            "phase": self.phase,
            "mode": self.mode,
        }

        if self.uploaded:
            conf.update({
                "source": self.source,
                "batch_id": self.batch_id,
            })

        else:
            conf.update({
                "preset": (
                    self.preset
                    if self.preset is not None
                    else "vn_hospital"
                ),
                "n": (
                    self.n
                    if self.n is not None
                    else 10000
                ),
                "seed": (
                    self.seed
                    if self.seed is not None
                    else 44
                ),
            })

        if not self.uploaded and self.rates is not None:
            conf["rates64"] = base64.b64encode(
                json.dumps(
                    self.rates,
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode("utf-8")
            ).decode("ascii")

        return conf


class IngestionResponse(BaseModel):
    dag_id: str
    run_id: str

    source: str
    batch_id: str

    proposal_id: str | None = None

    phase: IngestionPhase
    mode: MappingMode

    state: str
    reused: bool

    status_url: str


PipelineState = Literal[
    "pending",
    "queued",
    "running",
    "success",
    "failed",
    "retrying",
    "skipped",
    "blocked",
    "unknown",
]


class PipelineTaskStatus(BaseModel):
    task_id: str

    state: PipelineState
    raw_state: str | None = None

    required: bool
    expected_skip: bool = False

    start_date: datetime | None = None
    end_date: datetime | None = None

    duration_seconds: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
    )

    try_number: int | None = Field(
        default=None,
        ge=0,
    )

    max_tries: int | None = Field(
        default=None,
        ge=0,
    )


class PipelineProgress(BaseModel):
    total_tasks: int = Field(ge=0)

    required_tasks: int = Field(ge=1)

    completed_tasks: int = Field(ge=0)

    failed_tasks: int = Field(ge=0)

    skipped_tasks: int = Field(ge=0)

    unexpected_skipped_tasks: int = Field(
        default=0,
        ge=0,
    )

    percent: float = Field(
        ge=0,
        le=100,
        allow_inf_nan=False,
    )

    @model_validator(mode="after")
    def validate_progress(self):
        if self.required_tasks > self.total_tasks:
            raise ValueError(
                "Required tasks exceed total tasks"
            )

        if (
            self.completed_tasks
            + self.failed_tasks
            + self.unexpected_skipped_tasks
            > self.required_tasks
        ):
            raise ValueError(
                "Invalid required task counters"
            )

        if self.skipped_tasks > self.total_tasks:
            raise ValueError(
                "Invalid skipped task counter"
            )

        if (
            self.unexpected_skipped_tasks
            > self.skipped_tasks
        ):
            raise ValueError(
                "Invalid unexpected skip counter"
            )

        expected_percent = round(
            self.completed_tasks
            / self.required_tasks
            * 100,
            2,
        )

        if abs(
            self.percent - expected_percent
        ) > 0.001:
            raise ValueError(
                "Progress percentage is inconsistent"
            )

        return self


class PipelineStatusResponse(BaseModel):
    dag_id: str
    run_id: str

    source: str
    batch_id: str

    proposal_id: str | None = None

    phase: IngestionPhase
    mode: MappingMode

    state: PipelineState
    raw_state: str | None = None

    terminal: bool

    queued_at: datetime | None = None
    start_date: datetime | None = None
    end_date: datetime | None = None

    duration_seconds: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
    )

    queue_duration_seconds: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
    )

    progress: PipelineProgress

    tasks: list[PipelineTaskStatus]

    observed_at: datetime

    poll_after_seconds: int | None = Field(
        default=None,
        ge=1,
    )
