"""Semantic validation for multi-dataset mapping approvals."""

import math

from agent.harmonizer.catalog import (
    SLOT_BY_NAME,
    MEASUREMENT_SLOT_META,
    DATE_FORMAT_CHOICES,
    GENDER_MAP_PRESETS,
    normalize_ascii_unit,
)

from agent.harmonizer.models import MappingSpec

from agent.harmonizer.proposal_validator import (
    validate_proposal,
)


ALLOWED_DATE_FORMATS = frozenset(
    (*DATE_FORMAT_CHOICES, "AUTO")
)

ALLOWED_GENDER_MAPS = frozenset(
    GENDER_MAP_PRESETS
)


def validate_approved_mapping(
    spec: MappingSpec,
    available_columns: list[str],
) -> list[str]:
    """Validate one dataset without requiring all OMOP slots."""

    errors = validate_proposal(
        spec,
        available_columns,
    )

    for mapping in spec.mappings:

        column = mapping.source_column
        slot_name = mapping.semantic_slot

        slot = SLOT_BY_NAME.get(slot_name)

        if slot is None:
            continue

        if mapping.needs_review or mapping.conflict:
            errors.append(
                f"Unresolved review: {column!r}"
            )

        if not math.isfinite(mapping.margin):
            errors.append(
                f"Invalid margin: {column!r}"
            )

        # Measurement units.
        if slot.is_measurement:

            meta = MEASUREMENT_SLOT_META[slot_name]

            unit = normalize_ascii_unit(
                mapping.unit
            )

            if unit is None:
                errors.append(
                    f"Missing measurement unit: {column!r}"
                )

            elif unit not in meta["allowed_units"]:
                errors.append(
                    f"Unsupported unit for {slot_name}: "
                    f"{unit!r}"
                )

        elif mapping.unit is not None:
            errors.append(
                f"Unexpected unit: {column!r}"
            )

        # Date formats, including birth_date.
        if slot.is_date:

            date_format = mapping.date_format

            if date_format not in ALLOWED_DATE_FORMATS:
                errors.append(
                    f"Invalid date format: {column!r}"
                )

        elif mapping.date_format is not None:
            errors.append(
                f"Unexpected date format: {column!r}"
            )

        # Gender encoding.
        if slot_name == "gender":

            if mapping.gender_map not in ALLOWED_GENDER_MAPS:
                errors.append(
                    f"Invalid gender map: {column!r}"
                )

        elif mapping.gender_map is not None:
            errors.append(
                f"Unexpected gender map: {column!r}"
            )

        # Candidate metadata.
        for candidate in mapping.top_candidates:

            if candidate.slot not in SLOT_BY_NAME:
                errors.append(
                    f"Invalid candidate slot: {column!r}"
                )

            if (
                not math.isfinite(candidate.prob)
                or not 0 <= candidate.prob <= 1
            ):
                errors.append(
                    f"Invalid candidate probability: "
                    f"{column!r}"
                )

    return errors


def require_valid_approved_mapping(
    spec: MappingSpec,
    available_columns: list[str],
) -> None:

    errors = validate_approved_mapping(
        spec,
        available_columns,
    )

    if errors:
        raise ValueError("; ".join(errors))


EDITABLE_MAPPING_FIELDS = frozenset({
    "semantic_slot",
    "target_table",
    "unit",
    "date_format",
    "gender_map",
})

REVIEW_FIELDS = frozenset({
    "decided_by",
    "needs_review",
    "conflict",
    "explanation",
})


def validate_proposal_consistency(
    original: MappingSpec,
    approved: MappingSpec,
    available_columns: list[str],
) -> list[str]:
    """Verify that approved mappings preserve proposal provenance."""

    errors = validate_proposal(
        original,
        available_columns,
    )

    errors.extend(
        validate_approved_mapping(
            approved,
            available_columns,
        )
    )

    if errors:
        return errors

    original_payload = original.model_dump(
        mode="json",
        exclude={"mappings"},
    )

    approved_payload = approved.model_dump(
        mode="json",
        exclude={"mappings"},
    )

    if original_payload != approved_payload:
        errors.append(
            "Original proposal metadata changed"
        )

    original_by_column = {
        m.source_column: m
        for m in original.mappings
    }

    for current in approved.mappings:

        column = current.source_column
        previous = original_by_column[column]

        before = previous.model_dump(mode="json")
        after = current.model_dump(mode="json")

        changed_fields = {
            key
            for key in before.keys() | after.keys()
            if before.get(key) != after.get(key)
        }

        forbidden = changed_fields - (
            EDITABLE_MAPPING_FIELDS | REVIEW_FIELDS
        )

        if forbidden:
            errors.append(
                f"Immutable mapping metadata changed "
                f"for {column!r}: {sorted(forbidden)}"
            )

        requires_human = (
            bool(
                changed_fields & EDITABLE_MAPPING_FIELDS
            )
            or previous.needs_review
            or previous.conflict
            or bool(changed_fields & REVIEW_FIELDS)
        )

        if requires_human:

            if current.decided_by != "human":
                errors.append(
                    f"Human confirmation required: "
                    f"{column!r}"
                )

            if current.explanation != "Human mapping review":
                errors.append(
                    f"Invalid review explanation: "
                    f"{column!r}"
                )

    return errors


def require_proposal_consistency(
    original: MappingSpec,
    approved: MappingSpec,
    available_columns: list[str],
) -> None:

    errors = validate_proposal_consistency(
        original,
        approved,
        available_columns,
    )

    if errors:
        raise ValueError("; ".join(errors))
