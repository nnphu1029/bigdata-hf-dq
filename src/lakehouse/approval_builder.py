"""Build verified batch approval candidates from human reviews."""

from uuid import uuid4

from lakehouse.mapping_storage import validate_id

from lakehouse import bronze_reader

from lakehouse.hashing import canonical_sha256

from lakehouse.approval_contract import (
    DatasetApproval,
)

from lakehouse.approval_verification import (
    bronze_identity,
    index_by_dataset,
    require_equal,
    _verify_loaded_dataset_approval,
)

from lakehouse.review_contract import (
    BatchReviewRequest,
)

from lakehouse.review_service import (
    load_review_index,
    load_review_artifact,
    require_current_review,
    StaleReviewError,
)

from lakehouse.review_editor import (
    apply_review,
)


def build_batch_candidate(
    s3,
    request: BatchReviewRequest,
    *,
    approval_id: str | None = None,
) -> dict:
    """Build and verify approvals without publishing objects."""

    request = BatchReviewRequest.model_validate(
        request.model_dump(mode="python")
    )

    index, entries = load_review_index(
        s3,
        request.source,
        request.batch_id,
        request.batch_proposal_id,
    )

    if (
        request.manifest_sha256
        != index["manifest_sha256"]
    ):
        raise StaleReviewError(
            "Review manifest hash changed"
        )

    reviews = {
        item.dataset_id: item
        for item in request.datasets
    }

    require_equal(
        set(reviews),
        set(entries),
        "Reviewed dataset set",
    )

    manifest = bronze_reader.load_batch(
        s3,
        request.source,
        request.batch_id,
    )

    manifest_hash = canonical_sha256(manifest)

    require_equal(
        manifest_hash,
        request.manifest_sha256,
        "Current manifest hash",
    )

    require_equal(
        manifest["source"],
        request.source,
        "Manifest source",
    )

    require_equal(
        manifest["batch_id"],
        request.batch_id,
        "Manifest batch ID",
    )

    require_equal(
        index["manifest_version"],
        manifest["schema_version"],
        "Manifest version",
    )

    datasets = index_by_dataset(
        bronze_reader.list_datasets(manifest)
    )

    require_equal(
        set(datasets),
        set(entries),
        "Bronze dataset set",
    )

    # Reject stale requests before loading artifacts.
    for dataset_id, entry in entries.items():

        require_current_review(
            reviews[dataset_id],
            index,
            entry,
        )

    # One server-generated identity for the whole batch.
    if approval_id is None:
        approval_id = uuid4().hex

    validate_id(approval_id, "approval ID")

    approvals = []

    for dataset_id, entry in entries.items():

        dataset = datasets[dataset_id]

        artifact = load_review_artifact(
            s3,
            index,
            entry,
        )

        reviewed = apply_review(
            index,
            entry,
            artifact,
            reviews[dataset_id],
        )

        approved_hash = canonical_sha256(
            reviewed.model_dump(mode="json")
        )

        approval = DatasetApproval(
            source=request.source,
            batch_id=request.batch_id,
            batch_proposal_id=request.batch_proposal_id,
            approval_id=approval_id,
            manifest_sha256=manifest_hash,
            dataset_id=dataset_id,
            proposal_run_id=entry["run_id"],
            bronze=bronze_identity(dataset),
            original_mapping_sha256=(
                entry["original_mapping_sha256"]
            ),
            proposal_mapping_sha256=(
                entry["mapping_sha256"]
            ),
            approved_mapping_sha256=approved_hash,
            mapping_spec=reviewed,
        )

        _verify_loaded_dataset_approval(
            s3,
            approval,
            entry,
            dataset,
            manifest_hash,
            artifact,
        )

        approvals.append(approval)

        # Do not retain original artifacts across datasets.
        del artifact
        del reviewed

    # Detect manifest changes during review processing.
    current_manifest = bronze_reader.load_batch(
        s3,
        request.source,
        request.batch_id,
    )

    require_equal(
        canonical_sha256(current_manifest),
        manifest_hash,
        "Final Bronze manifest hash",
    )

    verification = {
        "source": request.source,
        "batch_id": request.batch_id,
        "batch_proposal_id": request.batch_proposal_id,
        "approval_id": approval_id,
        "manifest_sha256": manifest_hash,
        "dataset_count": len(approvals),
        "verified_datasets": len(approvals),
        "total_rows": manifest["total_records"],
        "status": "VERIFIED",
    }

    return {
        "source": request.source,
        "batch_id": request.batch_id,
        "batch_proposal_id": request.batch_proposal_id,
        "approval_id": approval_id,
        "manifest_sha256": manifest_hash,
        "dataset_count": len(approvals),
        "status": "VERIFIED",
        "verification": verification,
        "approvals": approvals,
    }
