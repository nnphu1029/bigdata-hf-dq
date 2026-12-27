"""Application service for idempotent mapping approval."""

from lakehouse.approval_identity import (
    build_request_identity,
)

from lakehouse.approval_recovery import claim_request

from lakehouse.approval_builder import build_batch_candidate

from lakehouse.approval_publication import (
    approval_ready,
    publish_approval,
)

from lakehouse.approval_reader import (
    read_published_approval,
)

from lakehouse.review_contract import BatchReviewRequest


def submit_approval(
    s3,
    request: BatchReviewRequest,
    *,
    reviewer: str,
    reason_code: str,
    idempotency_key: str,
):
    """Approve a batch through a trusted backend caller."""

    request = BatchReviewRequest.model_validate(
        request.model_dump(mode="python")
    )

    identity = build_request_identity(
        request,
        reviewer=reviewer,
        reason_code=reason_code,
        idempotency_key=idempotency_key,
    )

    if approval_ready(
        s3,
        identity.source,
        identity.batch_id,
        identity.approval_id,
    ):
        from lakehouse.approval_recovery import (
            ApprovalConflictError,
        )

        result = read_published_approval(
            s3,
            identity.source,
            identity.batch_id,
            identity.approval_id,
        )

        if (
            result["index"].request_sha256
            != identity.audit.request_sha256
        ):
            raise ApprovalConflictError(
                "Idempotency key bound to another request"
            )

        return result

    identity = claim_request(
        s3,
        identity,
    )

    if approval_ready(
        s3,
        identity.source,
        identity.batch_id,
        identity.approval_id,
    ):
        return read_published_approval(
            s3,
            identity.source,
            identity.batch_id,
            identity.approval_id,
        )

    candidate = build_batch_candidate(
        s3,
        request,
        approval_id=identity.approval_id,
    )

    return publish_approval(
        s3,
        candidate["approvals"],
        identity.audit,
        identity=identity,
    )
