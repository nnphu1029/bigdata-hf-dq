"""Contracts for immutable approval publication and audit."""

from datetime import datetime, timezone
from typing import Literal

from pydantic import Field, model_validator

from lakehouse.approval_contract import (
    ContractModel,
    ApprovalIdentity,
    ApprovalIndex,
    ApprovalReceipt,
    SHA256,
    publication_keys,
)


MAX_MARKER_BYTES = 64 * 1024

ReasonCode = Literal[
    "MAPPING_CONFIRMED",
    "MAPPING_CORRECTED",
    "REVIEW_RESOLVED",
]


def parse_utc_timestamp(value: str) -> datetime:
    """Require an explicit UTC timestamp."""

    timestamp = datetime.fromisoformat(value)

    if timestamp.utcoffset() is None:
        raise ValueError("Timezone required")

    if timestamp.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("UTC timestamp required")

    return timestamp


def validate_reviewer(value: str) -> None:
    """Validate Unicode reviewer identity without control characters."""

    from unicodedata import category

    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 128
        or value != value.strip(" ")
        or category(value[0])[0] not in ("L", "N")
        or any(
            category(char)[0] not in ("L", "N", "M")
            and char not in " ._:@-"
            for char in value
        )
    ):
        raise ValueError("Invalid reviewer identity")


class ApprovalAudit(ContractModel):
    """Server-generated audit metadata."""

    reviewer: str = Field(
        min_length=1,
        max_length=128,
    )

    reviewed_at: str

    reason_code: ReasonCode

    request_sha256: SHA256

    @model_validator(mode="after")
    def validate_audit(self):

        validate_reviewer(self.reviewer)

        parse_utc_timestamp(self.reviewed_at)

        return self


class PublishedApprovalIndex(ApprovalIndex):
    """Complete approval index eligible for publication."""

    reason_code: ReasonCode

    request_sha256: SHA256

    request: ApprovalReceipt

    @model_validator(mode="after")
    def validate_publication(self):

        validate_reviewer(self.reviewer)

        parse_utc_timestamp(self.reviewed_at)

        index_key, _ = publication_keys(
            self.source,
            self.batch_id,
            self.approval_id,
        )

        expected = (
            index_key.rsplit("/", 1)[0]
            + "/request.json"
        )

        if self.request.key != expected:
            raise ValueError("Request receipt key mismatch")

        return self


class ApprovalPublicationMarker(ApprovalIdentity):
    """Commit marker referencing the immutable index."""

    dataset_count: int = Field(gt=0)

    index: ApprovalReceipt

    @model_validator(mode="after")
    def validate_marker(self):

        expected_key, _ = publication_keys(
            self.source,
            self.batch_id,
            self.approval_id,
        )

        if self.index.key != expected_key:
            raise ValueError(
                "Approval index key mismatch"
            )

        return self


def require_marker_index_consistency(
    marker: ApprovalPublicationMarker,
    index: PublishedApprovalIndex,
) -> None:
    """Ensure the commit marker identifies the exact index."""

    fields = (
        "schema_version",
        "status",
        "source",
        "batch_id",
        "batch_proposal_id",
        "approval_id",
        "manifest_sha256",
        "dataset_count",
    )

    for field in fields:

        if getattr(marker, field) != getattr(index, field):
            raise ValueError(
                f"Marker/index {field} mismatch"
            )


def build_audit(
    *,
    reviewer: str,
    reason_code: ReasonCode,
    request_sha256: str,
) -> ApprovalAudit:
    """Construct audit metadata at the trusted backend boundary."""

    return ApprovalAudit(
        reviewer=reviewer,
        reviewed_at=datetime.now(
            timezone.utc
        ).isoformat(),
        reason_code=reason_code,
        request_sha256=request_sha256,
    )
