"""Stable identities and request binding for approval retries."""

import re

from datetime import datetime, timezone

from pydantic import model_validator

from lakehouse.hashing import canonical_sha256

from lakehouse.approval_contract import (
    ContractModel,
    HexID,
    SHA256,
    SourceName,
    approval_prefix,
)

from lakehouse.approval_publication_contract import (
    ApprovalAudit,
    ReasonCode,
)

from lakehouse.review_contract import BatchReviewRequest


KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{16,128}")


class ApprovalRequestIdentity(ContractModel):

    source: SourceName
    batch_id: HexID
    batch_proposal_id: HexID
    approval_id: HexID
    manifest_sha256: SHA256

    audit: ApprovalAudit

    @model_validator(mode="after")
    def validate_identity(self):

        approval_prefix(
            self.source,
            self.batch_id,
            self.approval_id,
        )

        return self


def build_request_identity(
    request: BatchReviewRequest,
    *,
    reviewer: str,
    reason_code: ReasonCode,
    idempotency_key: str,
) -> ApprovalRequestIdentity:

    if not isinstance(idempotency_key, str) or not (
        KEY_PATTERN.fullmatch(idempotency_key)
    ):
        raise ValueError("Invalid idempotency key")

    request = BatchReviewRequest.model_validate(
        request.model_dump(mode="python")
    )

    payload = request.model_dump(mode="json")

    # Canonicalize dataset and column ordering.
    for dataset in payload["datasets"]:
        dataset["columns"].sort(
            key=lambda item: item["source_column"]
        )

    payload["datasets"].sort(
        key=lambda item: item["dataset_id"]
    )

    request_hash = canonical_sha256({
        "request": payload,
        "reviewer": reviewer,
        "reason_code": reason_code,
    })

    approval_id = canonical_sha256({
        "namespace": "medharmoniq:approval:v3",
        "source": request.source,
        "batch_id": request.batch_id,
        "reviewer": reviewer,
        "idempotency_key": idempotency_key,
    })[:32]

    return ApprovalRequestIdentity(
        source=request.source,
        batch_id=request.batch_id,
        batch_proposal_id=request.batch_proposal_id,
        approval_id=approval_id,
        manifest_sha256=request.manifest_sha256,
        audit=ApprovalAudit(
            reviewer=reviewer,
            reviewed_at=datetime.now(
                timezone.utc
            ).isoformat(),
            reason_code=reason_code,
            request_sha256=request_hash,
        ),
    )


def request_key(identity: ApprovalRequestIdentity):

    return approval_prefix(
        identity.source,
        identity.batch_id,
        identity.approval_id,
    ) + "request.json"
