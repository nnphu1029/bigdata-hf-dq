"""Public response schemas for mapping proposals."""

from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from api.schemas import MappingMode


class MappingResponseModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        hide_input_in_errors=True,
    )


class MappingDatasetSummary(MappingResponseModel):

    dataset_id: str = Field(
        pattern=r"^file-[0-9]{4,}(?:-sheet-[0-9]{4,})?$"
    )

    run_id: str = Field(
        pattern=r"^[a-f0-9]{32}$"
    )

    format: Literal[
        "csv", "json", "jsonl", "ndjson", "parquet"
    ]

    sheet: str | None = None

    total_rows: int = Field(ge=1)
    sample_rows: int = Field(ge=1)

    column_count: int = Field(ge=1)
    needs_review: int = Field(ge=0)
    conflicts: int = Field(ge=0)

    status: Literal["PENDING_REVIEW"]

    @model_validator(mode="after")
    def validate_counts(self):

        if self.sample_rows > self.total_rows:
            raise ValueError("Invalid sample count")

        if self.needs_review > self.column_count:
            raise ValueError("Invalid review count")

        if self.conflicts > self.column_count:
            raise ValueError("Invalid conflict count")

        return self


class MappingProposalSummary(MappingResponseModel):

    schema_version: Literal[1]

    source: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9_-]+$",
    )

    batch_id: str = Field(
        pattern=r"^[a-f0-9]{32}$"
    )

    proposal_id: str = Field(
        pattern=r"^[a-f0-9]{32}$"
    )

    mode: MappingMode
    status: Literal["PENDING_REVIEW"]

    dataset_count: int = Field(ge=1)
    completed_datasets: int = Field(ge=1)

    total_rows: int = Field(ge=1)
    total_sample_rows: int = Field(ge=1)

    total_columns: int = Field(ge=1)
    total_needs_review: int = Field(ge=0)
    total_conflicts: int = Field(ge=0)

    review_rate: float = Field(
        ge=0,
        le=1,
        allow_inf_nan=False,
    )

    created_at: datetime
    published_at: datetime

    @model_validator(mode="after")
    def validate_summary(self):

        if self.completed_datasets != self.dataset_count:
            raise ValueError("Incomplete proposal")

        if self.total_sample_rows > self.total_rows:
            raise ValueError("Invalid sample count")

        if self.total_needs_review > self.total_columns:
            raise ValueError("Invalid review count")

        if self.total_conflicts > self.total_columns:
            raise ValueError("Invalid conflict count")

        expected = round(
            self.total_needs_review / self.total_columns,
            6,
        )

        if abs(self.review_rate - expected) > 1e-8:
            raise ValueError("Invalid review rate")

        if (
            self.created_at.utcoffset() is None
            or self.published_at.utcoffset() is None
        ):
            raise ValueError("Timezone required")

        if self.published_at < self.created_at:
            raise ValueError("Invalid publication time")

        return self


class MappingProposalDetail(MappingProposalSummary):

    datasets: list[MappingDatasetSummary]

    @model_validator(mode="after")
    def validate_datasets(self):

        if len(self.datasets) != self.dataset_count:
            raise ValueError("Dataset count mismatch")

        identifiers = {
            item.dataset_id for item in self.datasets
        }

        if len(identifiers) != len(self.datasets):
            raise ValueError("Duplicate dataset")

        checks = (
            sum(d.total_rows for d in self.datasets)
                == self.total_rows,

            sum(d.sample_rows for d in self.datasets)
                == self.total_sample_rows,

            sum(d.column_count for d in self.datasets)
                == self.total_columns,

            sum(d.needs_review for d in self.datasets)
                == self.total_needs_review,

            sum(d.conflicts for d in self.datasets)
                == self.total_conflicts,
        )

        if not all(checks):
            raise ValueError("Dataset aggregate mismatch")

        return self


class MappingProposalList(MappingResponseModel):

    source: str
    batch_id: str

    count: int = Field(ge=0)

    proposals: list[MappingProposalSummary]

    next_cursor: str | None = None

    @model_validator(mode="after")
    def validate_list(self):

        if self.count != len(self.proposals):
            raise ValueError("Proposal count mismatch")

        identifiers = set()

        for proposal in self.proposals:

            if (
                proposal.source != self.source
                or proposal.batch_id != self.batch_id
            ):
                raise ValueError("Proposal identity mismatch")

            if proposal.proposal_id in identifiers:
                raise ValueError("Duplicate proposal")

            identifiers.add(proposal.proposal_id)

        return self
