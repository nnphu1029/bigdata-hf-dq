"""Immutable storage for approved mapping artifacts."""

from lakehouse import mapping_storage

from lakehouse.approval_contract import (
    DatasetApproval,
    ApprovalReceipt,
    dataset_key,
    publication_keys,
)

from lakehouse.approval_publication_contract import (
    PublishedApprovalIndex,
    ApprovalPublicationMarker,
    MAX_MARKER_BYTES,
)


def store_dataset_approval(
    s3,
    approval: DatasetApproval,
) -> ApprovalReceipt:
    """Persist one validated dataset approval."""

    approval = DatasetApproval.model_validate(
        approval.model_dump(mode="python")
    )

    key = dataset_key(
        approval.source,
        approval.batch_id,
        approval.approval_id,
        approval.dataset_id,
    )

    receipt = mapping_storage._write_immutable_json(
        s3,
        key,
        approval.model_dump(mode="json"),
    )

    return ApprovalReceipt.model_validate(receipt)


def store_approval_index(
    s3,
    index: PublishedApprovalIndex,
) -> ApprovalReceipt:
    """Persist the complete immutable approval index."""

    index = PublishedApprovalIndex.model_validate(
        index.model_dump(mode="python")
    )

    key, _ = publication_keys(
        index.source,
        index.batch_id,
        index.approval_id,
    )

    receipt = mapping_storage._write_immutable_json(
        s3,
        key,
        index.model_dump(mode="json"),
    )

    return ApprovalReceipt.model_validate(receipt)


def _store_publication_marker(
    s3,
    marker: ApprovalPublicationMarker,
) -> ApprovalReceipt:
    """Internal commit operation for the publication service."""

    marker = ApprovalPublicationMarker.model_validate(
        marker.model_dump(mode="python")
    )

    _, key = publication_keys(
        marker.source,
        marker.batch_id,
        marker.approval_id,
    )

    receipt = mapping_storage._write_immutable_json(
        s3,
        key,
        marker.model_dump(mode="json"),
        max_bytes=MAX_MARKER_BYTES,
    )

    return ApprovalReceipt.model_validate(receipt)


def read_approval_json(
    s3,
    receipt: ApprovalReceipt,
    *,
    expected_key: str,
) -> dict:
    """Read and verify an approval object against its receipt."""

    receipt = ApprovalReceipt.model_validate(
        receipt.model_dump(mode="python")
    )

    if not expected_key.startswith(
        "mapping_approvals/"
    ):
        raise ValueError("Invalid approval prefix")

    if receipt.key != expected_key:
        raise ValueError("Approval artifact key mismatch")

    payload = mapping_storage.read_verified_json(
        s3,
        receipt.model_dump(mode="json"),
    )

    if not isinstance(payload, dict):
        raise ValueError("Invalid approval artifact")

    return payload
