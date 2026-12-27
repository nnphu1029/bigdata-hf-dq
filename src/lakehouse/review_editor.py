"""Apply confirmed human edits to immutable mapping proposals."""

from agent.harmonizer.catalog import (
    SLOT_BY_NAME,
    normalize_ascii_unit,
)

from agent.harmonizer.models import MappingSpec

from lakehouse.hashing import canonical_sha256

from lakehouse.review_contract import (
    DatasetReviewRequest,
)

from lakehouse.review_service import (
    require_current_review,
)

from lakehouse.approval_validator import (
    require_proposal_consistency,
)


class ReviewEditError(ValueError):
    """Invalid or unconfirmed mapping edit."""


def apply_review(
    index,
    entry,
    artifact,
    request: DatasetReviewRequest,
) -> MappingSpec:
    """Build a reviewed mapping without mutating its proposal."""

    # Revalidate request to detect post-construction mutations.
    request = DatasetReviewRequest.model_validate(
        request.model_dump(mode="python")
    )

    require_current_review(
        request,
        index,
        entry,
    )

    raw_spec = artifact["mapping_spec"]

    if canonical_sha256(raw_spec) != (
        entry["mapping_sha256"]
    ):
        raise ReviewEditError(
            "Original mapping hash mismatch"
        )

    original = MappingSpec.model_validate(
        raw_spec
    )

    source_columns = artifact["source"]["columns"]

    original_names = [
        row.source_column
        for row in original.mappings
    ]

    if (
        len(original_names) != len(set(original_names))
        or len(source_columns) != len(set(source_columns))
        or set(original_names) != set(source_columns)
    ):
        raise ReviewEditError(
            "Invalid original source columns"
        )

    edits = {
        row.source_column: row
        for row in request.columns
    }

    if set(edits) != set(source_columns):
        raise ReviewEditError(
            "Review must cover every source column"
        )

    # Preserve original AI metadata and column ordering.
    reviewed = original.model_copy(deep=True)

    for row in reviewed.mappings:

        edit = edits[row.source_column]

        slot = SLOT_BY_NAME[edit.semantic_slot]

        values = {
            "semantic_slot": edit.semantic_slot,
            "target_table": slot.target_table,
            "unit": normalize_ascii_unit(edit.unit),
            "date_format": edit.date_format,
            "gender_map": edit.gender_map,
        }

        changed = any(
            getattr(row, field) != value
            for field, value in values.items()
        )

        requires_confirmation = (
            changed
            or row.needs_review
            or row.conflict
        )

        if requires_confirmation and not edit.confirmed:

            raise ReviewEditError(
                f"Confirmation required: "
                f"{row.source_column!r}"
            )

        if not edit.confirmed:
            continue

        for field, value in values.items():
            setattr(row, field, value)

        row.decided_by = "human"
        row.needs_review = False
        row.conflict = False
        row.explanation = "Human mapping review"

    # Reuse the existing approval validator.
    require_proposal_consistency(
        original,
        reviewed,
        source_columns,
    )

    return reviewed
