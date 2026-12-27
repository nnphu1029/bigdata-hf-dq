"""Verified reader for committed approval versions."""

from lakehouse.approval_contract import (
    DatasetApproval,
    dataset_key,
    publication_keys,
    approval_prefix,
)

from lakehouse.approval_publication_contract import (
    PublishedApprovalIndex,
    ApprovalPublicationMarker,
    MAX_MARKER_BYTES,
    require_marker_index_consistency,
)

from lakehouse.approval_identity import (
    ApprovalRequestIdentity,
)

from lakehouse.approval_recovery import read_existing

from lakehouse.approval_validator import (
    require_valid_approved_mapping,
)

from lakehouse.approval_storage import read_approval_json


def read_published_approval(
    s3,
    source,
    batch_id,
    approval_id,
):
    """Load a committed approval and verify its artifacts."""

    index_key, marker_key = publication_keys(
        source,
        batch_id,
        approval_id,
    )

    raw_marker, marker_receipt, published_at = read_existing(
        s3,
        marker_key,
        max_bytes=MAX_MARKER_BYTES,
        include_last_modified=True,
    )

    marker = ApprovalPublicationMarker.model_validate(
        raw_marker
    )

    if (
        marker.source,
        marker.batch_id,
        marker.approval_id,
    ) != (
        source,
        batch_id,
        approval_id,
    ):
        raise ValueError("Publication marker identity mismatch")

    raw_index = read_approval_json(
        s3,
        marker.index,
        expected_key=index_key,
    )

    index = PublishedApprovalIndex.model_validate(
        raw_index
    )

    require_marker_index_consistency(
        marker,
        index,
    )

    request_path = approval_prefix(
        source,
        batch_id,
        approval_id,
    ) + "request.json"

    raw_request = read_approval_json(
        s3,
        index.request,
        expected_key=request_path,
    )

    identity = ApprovalRequestIdentity.model_validate(
        raw_request
    )

    identity_fields = (
        "source",
        "batch_id",
        "batch_proposal_id",
        "approval_id",
        "manifest_sha256",
    )

    for field in identity_fields:
        if getattr(identity, field) != getattr(index, field):
            raise ValueError(
                f"Request/index {field} mismatch"
            )

    audit_fields = (
        "reviewer",
        "reviewed_at",
        "reason_code",
        "request_sha256",
    )

    for field in audit_fields:
        if getattr(identity.audit, field) != getattr(index, field):
            raise ValueError(
                f"Audit/index {field} mismatch"
            )

    approvals = []

    for entry in index.datasets:

        expected_key = dataset_key(
            source,
            batch_id,
            approval_id,
            entry.dataset_id,
        )

        raw = read_approval_json(
            s3,
            entry.artifact,
            expected_key=expected_key,
        )

        approval = DatasetApproval.model_validate(
            raw
        )

        for field in identity_fields:
            if getattr(approval, field) != getattr(index, field):
                raise ValueError(
                    f"Dataset/index {field} mismatch"
                )

        for field in (
            "dataset_id",
            "proposal_run_id",
            "proposal_mapping_sha256",
            "approved_mapping_sha256",
        ):
            if getattr(approval, field) != getattr(entry, field):
                raise ValueError(
                    f"Dataset entry {field} mismatch"
                )

        require_valid_approved_mapping(
            approval.mapping_spec,
            approval.bronze.columns,
        )

        approvals.append(approval)

    return {
        "source": source,
        "batch_id": batch_id,
        "approval_id": approval_id,
        "status": "APPROVED",
        "published": True,
        "published_at": published_at,
        "dataset_count": index.dataset_count,
        "index": index,
        "approvals": approvals,
        "marker_receipt": marker_receipt,
    }
