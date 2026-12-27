"""Read-only dataset review service for published proposals."""

from lakehouse import (
    mapping_storage as storage,
    mapping_publication as publication,
)

from lakehouse.approval_verification import (
    require_equal,
    index_by_dataset,
)

from lakehouse.review_contract import (
    DatasetReviewRequest,
)


class StaleReviewError(ValueError):
    """Review no longer matches its referenced proposal."""


class ReviewDatasetNotFoundError(LookupError):
    """Requested dataset does not exist in the proposal."""


def load_review_index(
    s3,
    source,
    batch_id,
    proposal_id,
):
    """Load and verify a published proposal index."""

    storage.validate_source(source)
    storage.validate_id(batch_id, "batch ID")
    storage.validate_id(proposal_id, "proposal ID")

    if len(source) > 128:
        raise ValueError("Source too long")

    index = publication.read_published_index(
        s3,
        source,
        batch_id,
        proposal_id,
    )

    entries = index_by_dataset(
        index["datasets"]
    )

    require_equal(
        len(entries),
        index["dataset_count"],
        "Proposal dataset count",
    )

    return index, entries


def load_review_artifact(
    s3,
    index,
    entry,
):
    """Verify one dataset artifact against its index."""

    receipt = entry["artifact"]

    expected = {
        "source": index["source"],
        "batch_id": index["batch_id"],
        "batch_proposal_id":
            index["batch_proposal_id"],
        "dataset_id": entry["dataset_id"],
        "run_id": entry["run_id"],
        "mapping_sha256": entry["mapping_sha256"],
        "original_mapping_sha256":
            entry["original_mapping_sha256"],
    }

    for key, value in expected.items():

        require_equal(
            receipt[key],
            value,
            f"Review receipt {key}",
        )

    artifact = storage.read_mapping_artifact(
        s3,
        receipt,
    )

    identity = artifact["source"]

    expected_identity = {
        "manifest_sha256":
            index["manifest_sha256"],
        "total_rows": entry["total_rows"],
        "sample_rows": entry["sample_rows"],
        "format": entry["format"],
    }

    for key, value in expected_identity.items():

        require_equal(
            identity[key],
            value,
            f"Review artifact {key}",
        )

    mappings = artifact["mapping_spec"]["mappings"]

    require_equal(
        len(mappings),
        entry["column_count"],
        "Review column count",
    )

    names = [
        row["source_column"]
        for row in mappings
    ]

    if len(names) != len(set(names)):
        raise ValueError("Duplicate mapping column")

    require_equal(
        set(names),
        set(identity["columns"]),
        "Review source columns",
    )

    require_equal(
        sum(row["needs_review"] for row in mappings),
        entry["needs_review"],
        "Review flag count",
    )

    require_equal(
        sum(row["conflict"] for row in mappings),
        entry["conflicts"],
        "Review conflict count",
    )

    return artifact


def require_current_review(
    request: DatasetReviewRequest,
    index,
    entry,
):
    """Reject a request bound to different proposal metadata."""

    checks = (
        (request.source, index["source"]),
        (request.batch_id, index["batch_id"]),
        (
            request.batch_proposal_id,
            index["batch_proposal_id"],
        ),
        (
            request.dataset_id,
            entry["dataset_id"],
        ),
        (
            request.proposal_run_id,
            entry["run_id"],
        ),
        (
            request.proposal_mapping_sha256,
            entry["mapping_sha256"],
        ),
    )

    if not all(a == b for a, b in checks):
        raise StaleReviewError(
            "Review proposal identity changed"
        )


def build_review_snapshot(
    index,
    entry,
    artifact,
):
    """Project safe fields for the review interface."""

    columns = []

    for row in artifact["mapping_spec"]["mappings"]:

        columns.append({
            "source_column": row["source_column"],
            "semantic_slot": row["semantic_slot"],
            "target_table": row["target_table"],
            "unit": row.get("unit"),
            "date_format": row.get("date_format"),
            "gender_map": row.get("gender_map"),
            "confidence": row["confidence"],
            "margin": row["margin"],
            "decided_by": row["decided_by"],
            "needs_review": row["needs_review"],
            "conflict": row["conflict"],
            "confirmed": False,
            "top_candidates": [
                {
                    "slot": item["slot"],
                    "prob": item["prob"],
                }
                for item in row.get(
                    "top_candidates", []
                )
            ],
        })

    return {
        "source": index["source"],
        "batch_id": index["batch_id"],
        "batch_proposal_id":
            index["batch_proposal_id"],
        "manifest_sha256":
            index["manifest_sha256"],
        "dataset_id": entry["dataset_id"],
        "proposal_run_id": entry["run_id"],
        "proposal_mapping_sha256":
            entry["mapping_sha256"],
        "format": entry["format"],
        "total_rows": entry["total_rows"],
        "column_count": entry["column_count"],
        "needs_review": entry["needs_review"],
        "conflicts": entry["conflicts"],
        "status": "PENDING_REVIEW",
        "columns": columns,
    }


def get_dataset_review(
    s3,
    source,
    batch_id,
    proposal_id,
    dataset_id,
):
    """Read a single dataset review snapshot."""

    storage.validate_dataset_id(dataset_id)

    index, entries = load_review_index(
        s3,
        source,
        batch_id,
        proposal_id,
    )

    entry = entries.get(dataset_id)

    if entry is None:
        raise ReviewDatasetNotFoundError(
            "Dataset not found"
        )

    artifact = load_review_artifact(
        s3,
        index,
        entry,
    )

    return build_review_snapshot(
        index,
        entry,
        artifact,
    )
