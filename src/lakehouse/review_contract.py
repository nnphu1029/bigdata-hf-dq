"""Client-facing contracts for dataset mapping review."""

from pydantic import Field, model_validator

from agent.harmonizer.catalog import SLOT_BY_NAME

from lakehouse.approval_contract import (
    ContractModel,
    SourceName,
    HexID,
    SHA256,
    DatasetID,
)


class ColumnReview(ContractModel):
    """Only explicitly editable mapping fields."""

    source_column: str = Field(min_length=1)
    semantic_slot: str = Field(min_length=1)

    unit: str | None
    date_format: str | None
    gender_map: str | None

    confirmed: bool

    @model_validator(mode="after")
    def validate_column(self):

        if not self.source_column.strip():
            raise ValueError("Empty source column")

        if self.semantic_slot not in SLOT_BY_NAME:
            raise ValueError("Invalid semantic slot")

        return self


class DatasetReviewRequest(ContractModel):
    """Review snapshot bound to an immutable proposal."""

    source: SourceName
    batch_id: HexID
    batch_proposal_id: HexID
    dataset_id: DatasetID

    proposal_run_id: HexID
    proposal_mapping_sha256: SHA256

    columns: list[ColumnReview] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_columns(self):

        names = [
            column.source_column
            for column in self.columns
        ]

        if len(set(names)) != len(names):
            raise ValueError("Duplicate review column")

        return self


class BatchReviewRequest(ContractModel):
    """Complete set of dataset reviews for one proposal."""

    source: SourceName
    batch_id: HexID
    batch_proposal_id: HexID

    manifest_sha256: SHA256

    datasets: list[DatasetReviewRequest] = Field(
        min_length=1
    )

    @model_validator(mode="after")
    def validate_datasets(self):

        seen = set()

        for dataset in self.datasets:

            if dataset.dataset_id in seen:
                raise ValueError("Duplicate dataset review")

            seen.add(dataset.dataset_id)

            if dataset.source != self.source:
                raise ValueError("Review source mismatch")

            if dataset.batch_id != self.batch_id:
                raise ValueError("Review batch mismatch")

            if (
                dataset.batch_proposal_id
                != self.batch_proposal_id
            ):
                raise ValueError("Review proposal mismatch")

        return self
