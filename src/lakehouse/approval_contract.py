"""Shared contract for immutable multi-dataset mapping approvals."""

from lakehouse.mapping_storage import (
    validate_source,
    validate_id,
    validate_dataset_id,
)

SCHEMA_VERSION = 3

BUCKET = "silver"
PREFIX = "mapping_approvals"

STATUS_APPROVED = "APPROVED"

MAX_ARTIFACT_BYTES = 16 * 1024 * 1024


def approval_prefix(source, batch_id, approval_id):
    """Build a validated approval storage prefix."""

    validate_source(source)
    validate_id(batch_id, "batch ID")
    validate_id(approval_id, "approval ID")

    return (
        f"{PREFIX}/source={source}/"
        f"batch_id={batch_id}/"
        f"approval_id={approval_id}/"
    )


def dataset_key(source, batch_id, approval_id, dataset_id):
    """Return the storage key for an approved dataset."""

    validate_dataset_id(dataset_id)

    return (
        approval_prefix(source, batch_id, approval_id)
        + f"datasets/{dataset_id}.json"
    )


def publication_keys(source, batch_id, approval_id):
    """Return index and publication marker keys."""

    prefix = approval_prefix(
        source,
        batch_id,
        approval_id,
    )

    return (
        prefix + "index.json",
        prefix + "_SUCCESS",
    )


# Approved Mapping V3 data contracts.

from datetime import datetime
from typing import Literal, Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from agent.harmonizer.models import MappingSpec
from lakehouse.hashing import canonical_sha256


HexID = Annotated[
    str, Field(pattern=r"^[a-f0-9]{32}$")
]

SHA256 = Annotated[
    str, Field(pattern=r"^[a-f0-9]{64}$")
]

DatasetID = Annotated[
    str,
    Field(pattern=r"^file-[0-9]{4,}(-sheet-[0-9]{4,})?$"),
]

SourceName = Annotated[
    str, Field(pattern=r"^[A-Za-z0-9_-]+$")
]


class ContractModel(BaseModel):

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
    )


class BronzeIdentity(ContractModel):

    bucket: Literal["bronze"]
    key: str = Field(min_length=1)
    etag: str = Field(min_length=1)
    version_id: str | None = None
    sha256: SHA256

    total_rows: int = Field(ge=0)
    columns: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_columns(self):

        if len(set(self.columns)) != len(self.columns):
            raise ValueError("Duplicate source columns")

        if any(not name.strip() for name in self.columns):
            raise ValueError("Empty source column")

        return self


class ApprovalIdentity(ContractModel):

    schema_version: Literal[3] = 3
    status: Literal["APPROVED"] = "APPROVED"

    source: SourceName
    batch_id: HexID
    batch_proposal_id: HexID
    approval_id: HexID
    manifest_sha256: SHA256


class DatasetApproval(ApprovalIdentity):

    dataset_id: DatasetID
    proposal_run_id: HexID

    bronze: BronzeIdentity

    original_mapping_sha256: SHA256
    proposal_mapping_sha256: SHA256
    approved_mapping_sha256: SHA256

    mapping_spec: MappingSpec

    @model_validator(mode="after")
    def validate_mapping_hash(self):

        payload = self.mapping_spec.model_dump(
            mode="json"
        )

        if canonical_sha256(payload) != (
            self.approved_mapping_sha256
        ):
            raise ValueError("Approved mapping hash mismatch")

        if any(
            m.needs_review or m.conflict
            for m in self.mapping_spec.mappings
        ):
            raise ValueError("Unresolved mapping review")

        return self


class ApprovalReceipt(ContractModel):

    bucket: Literal["silver"]
    key: str = Field(min_length=1)
    etag: str = Field(min_length=1)
    version_id: str | None = None
    sha256: SHA256

    size_bytes: int = Field(
        gt=0,
        le=MAX_ARTIFACT_BYTES,
    )


class ApprovedDatasetEntry(ContractModel):

    dataset_id: DatasetID
    proposal_run_id: HexID

    proposal_mapping_sha256: SHA256
    approved_mapping_sha256: SHA256

    artifact: ApprovalReceipt


class ApprovalIndex(ApprovalIdentity):

    reviewer: str = Field(
        min_length=1,
        max_length=128,
    )

    reviewed_at: str

    dataset_count: int = Field(gt=0)

    datasets: list[ApprovedDatasetEntry] = Field(
        min_length=1
    )

    @model_validator(mode="after")
    def validate_index(self):

        if not self.reviewer.strip():
            raise ValueError("Missing reviewer")

        timestamp = datetime.fromisoformat(
            self.reviewed_at
        )

        if timestamp.utcoffset() is None:
            raise ValueError("Timezone required")

        ids = [d.dataset_id for d in self.datasets]

        if len(ids) != self.dataset_count:
            raise ValueError("Dataset count mismatch")

        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate dataset approval")

        for dataset in self.datasets:

            expected = dataset_key(
                self.source,
                self.batch_id,
                self.approval_id,
                dataset.dataset_id,
            )

            if dataset.artifact.key != expected:
                raise ValueError("Artifact key mismatch")

        return self
