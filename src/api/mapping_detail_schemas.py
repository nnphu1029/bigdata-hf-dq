"""Public dataset-level mapping response schemas."""

from pydantic import Field, model_validator

from api.mapping_schemas import (
    MappingResponseModel,
    MappingDatasetSummary,
)


class MappingCandidate(MappingResponseModel):
    slot: str
    prob: float = Field(ge=0, le=1, allow_inf_nan=False)


class MappingColumn(MappingResponseModel):
    source_column: str
    semantic_slot: str
    target_table: str

    confidence: float = Field(
        ge=0, le=1, allow_inf_nan=False
    )

    margin: float = Field(allow_inf_nan=False)

    decided_by: str
    needs_review: bool
    conflict: bool

    unit: str | None = None
    date_format: str | None = None

    top_candidates: list[MappingCandidate]


class ProfileColumn(MappingResponseModel):
    name: str
    inferred_dtype: str

    row_count: int = Field(ge=0)
    non_null_count: int = Field(ge=0)
    unique_count: int = Field(ge=0)

    null_rate: float = Field(ge=0, le=1)
    unique_ratio: float = Field(ge=0, le=1)
    int_ratio: float = Field(ge=0, le=1)

    full_non_null_count: int | None = Field(
        default=None, ge=0
    )

    full_null_rate: float | None = Field(
        default=None, ge=0, le=1
    )


class MappingProfile(MappingResponseModel):
    profile_version: int
    statistics_scope: str
    sampling_strategy: str

    row_count: int = Field(ge=0)
    sample_size: int = Field(ge=0)

    columns: list[ProfileColumn]


class MappingDatasetDetail(MappingResponseModel):
    source: str
    batch_id: str
    proposal_id: str

    dataset: MappingDatasetSummary

    mappings: list[MappingColumn]

    profile: MappingProfile

    profile_minimized: bool
    fully_anonymized: bool

    @model_validator(mode="after")
    def validate_detail(self):

        if len(self.mappings) != self.dataset.column_count:
            raise ValueError("Mapping count mismatch")

        names = [
            m.source_column for m in self.mappings
        ]

        profile_names = [
            c.name for c in self.profile.columns
        ]

        if len(set(names)) != len(names):
            raise ValueError("Duplicate mapping column")

        if len(set(profile_names)) != len(profile_names):
            raise ValueError("Duplicate profile column")

        if set(names) != set(profile_names):
            raise ValueError("Profile column mismatch")

        if sum(
            m.needs_review for m in self.mappings
        ) != self.dataset.needs_review:
            raise ValueError("Review count mismatch")

        if sum(
            m.conflict for m in self.mappings
        ) != self.dataset.conflicts:
            raise ValueError("Conflict count mismatch")

        if self.profile.sample_size != self.dataset.sample_rows:
            raise ValueError("Sample count mismatch")

        if not self.profile_minimized:
            raise ValueError("Profile is not minimized")

        return self
