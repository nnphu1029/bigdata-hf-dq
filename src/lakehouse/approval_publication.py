"""Publication protocol for immutable mapping approvals."""

from datetime import datetime, timezone

from lakehouse.approval_recovery import write_or_reuse
from lakehouse.approval_identity import request_key
from lakehouse.approval_recovery import read_existing
from lakehouse.approval_identity import ApprovalRequestIdentity
from lakehouse.approval_reader import read_published_approval

from lakehouse import (
    bronze_reader,
    approval_storage,
    approval_verification,
)

from lakehouse.hashing import canonical_sha256

from lakehouse.approval_contract import (
    DatasetApproval,
    dataset_key,
    ApprovedDatasetEntry,
    publication_keys,
)

from lakehouse.approval_publication_contract import (
    ApprovalAudit,
    PublishedApprovalIndex,
    ApprovalPublicationMarker,
    require_marker_index_consistency,
)


def approval_ready(
    s3,
    source,
    batch_id,
    approval_id,
) -> bool:
    """Check whether a publication marker exists."""

    _, marker_key = publication_keys(
        source,
        batch_id,
        approval_id,
    )

    result = s3.list_objects_v2(
        Bucket="silver",
        Prefix=marker_key,
        MaxKeys=1,
    )

    return any(
        item["Key"] == marker_key
        for item in result.get("Contents", [])
    )


def build_approval_index(
    approvals,
    receipts,
    audit,
    *,
    request_receipt,
) -> PublishedApprovalIndex:
    """Build a complete index from verified approvals."""

    if not approvals:
        raise ValueError("Empty approval batch")

    if len(approvals) != len(receipts):
        raise ValueError("Incomplete approval receipts")

    first = approvals[0]

    identity_fields = (
        "source",
        "batch_id",
        "batch_proposal_id",
        "approval_id",
        "manifest_sha256",
    )

    entries = []

    for approval, receipt in zip(
        approvals,
        receipts,
        strict=True,
    ):

        for field in identity_fields:

            if getattr(approval, field) != getattr(first, field):
                raise ValueError(
                    f"Approval identity {field} mismatch"
                )

        entries.append(
            ApprovedDatasetEntry(
                dataset_id=approval.dataset_id,
                proposal_run_id=approval.proposal_run_id,
                proposal_mapping_sha256=(
                    approval.proposal_mapping_sha256
                ),
                approved_mapping_sha256=(
                    approval.approved_mapping_sha256
                ),
                artifact=receipt,
            )
        )

    return PublishedApprovalIndex(
        source=first.source,
        batch_id=first.batch_id,
        batch_proposal_id=first.batch_proposal_id,
        approval_id=first.approval_id,
        manifest_sha256=first.manifest_sha256,
        reviewer=audit.reviewer,
        reviewed_at=audit.reviewed_at,
        reason_code=audit.reason_code,
        request_sha256=audit.request_sha256,
        request=request_receipt,
        dataset_count=len(entries),
        datasets=entries,
    )


def publish_approval(
    s3,
    approvals: list[DatasetApproval],
    audit: ApprovalAudit,
    *,
    identity: ApprovalRequestIdentity,
) -> dict:
    """Publish a complete approval version.

    Only trusted backend callers may invoke this function.
    Authentication and request binding belong to the
    application service boundary.
    """

    if not approvals:
        raise ValueError("Empty approval batch")

    audit = ApprovalAudit.model_validate(
        audit.model_dump(mode="python")
    )

    approvals = [
        DatasetApproval.model_validate(
            approval.model_dump(mode="python")
        )
        for approval in approvals
    ]

    first = approvals[0]

    identity = ApprovalRequestIdentity.model_validate(
        identity.model_dump(mode="python")
    )

    for field in (
        "source",
        "batch_id",
        "batch_proposal_id",
        "approval_id",
        "manifest_sha256",
    ):
        if getattr(identity, field) != getattr(first, field):
            raise ValueError(
                f"Request/approval {field} mismatch"
            )

    if identity.audit != audit:
        raise ValueError("Request audit mismatch")

    stored_request, request_receipt = read_existing(
        s3,
        request_key(identity),
        max_bytes=64 * 1024,
    )

    if stored_request != identity.model_dump(mode="json"):
        raise ValueError("Stored request identity mismatch")

    if approval_ready(
        s3,
        first.source,
        first.batch_id,
        first.approval_id,
    ):
        return read_published_approval(
            s3,
            first.source,
            first.batch_id,
            first.approval_id,
        )

    # Independently verify the complete batch before writing.
    verification = (
        approval_verification.verify_batch_approvals(
            s3,
            approvals,
        )
    )

    receipts = []

    # Each storage operation includes read-back verification.
    for approval in approvals:

        receipt = write_or_reuse(
            s3,
            dataset_key(
                approval.source,
                approval.batch_id,
                approval.approval_id,
                approval.dataset_id,
            ),
            approval.model_dump(mode="json"),
        )

        receipts.append(receipt)

    index = build_approval_index(
        approvals,
        receipts,
        audit,
        request_receipt=request_receipt,
    )

    index_key, marker_key = publication_keys(
        index.source,
        index.batch_id,
        index.approval_id,
    )

    index_receipt = write_or_reuse(
        s3,
        index_key,
        index.model_dump(mode="json"),
    )

    marker = ApprovalPublicationMarker(
        source=index.source,
        batch_id=index.batch_id,
        batch_proposal_id=index.batch_proposal_id,
        approval_id=index.approval_id,
        manifest_sha256=index.manifest_sha256,
        dataset_count=index.dataset_count,
        index=index_receipt,
    )

    require_marker_index_consistency(
        marker,
        index,
    )

    # Detect Bronze manifest changes before committing.
    current_manifest = bronze_reader.load_batch(
        s3,
        first.source,
        first.batch_id,
    )

    if canonical_sha256(current_manifest) != (
        first.manifest_sha256
    ):
        raise RuntimeError(
            "Bronze manifest changed before publication"
        )

    # Commit point: always write the marker last.
    marker_receipt = write_or_reuse(
        s3,
        marker_key,
        marker.model_dump(mode="json"),
        max_bytes=64 * 1024,
    )

    return read_published_approval(
        s3,
        index.source,
        index.batch_id,
        index.approval_id,
    )
