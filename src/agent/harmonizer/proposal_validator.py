"""Structural validation for pending mapping proposals."""

import math

from collections import Counter

from .catalog import SLOT_BY_NAME
from .models import MappingSpec


def validate_proposal(
    spec: MappingSpec,
    available_columns: list[str],
) -> list[str]:

    errors: list[str] = []

    expected = Counter(available_columns)

    actual = Counter(
        m.source_column for m in spec.mappings
    )

    if not available_columns:
        errors.append("Empty source schema")

    if any(count != 1 for count in expected.values()):
        errors.append("Duplicate source schema columns")

    for column in expected.keys() - actual.keys():
        errors.append(f"Missing mapping: {column!r}")

    for column in actual.keys() - expected.keys():
        errors.append(f"Unknown source column: {column!r}")

    for column, count in actual.items():
        if count > 1:
            errors.append(
                f"Duplicate column mapping: {column!r}"
            )

    seen_unique: dict[str, str] = {}

    for mapping in spec.mappings:

        slot = SLOT_BY_NAME.get(mapping.semantic_slot)

        if slot is None:
            errors.append(
                f"Invalid semantic slot: "
                f"{mapping.semantic_slot!r}"
            )
            continue

        if mapping.target_table != slot.target_table:
            errors.append(
                f"Invalid target table for "
                f"{mapping.source_column!r}"
            )

        if slot.unique_per_table:

            previous = seen_unique.get(
                mapping.semantic_slot
            )

            if previous is not None:
                errors.append(
                    f"Duplicate unique slot "
                    f"{mapping.semantic_slot!r}: "
                    f"{previous!r}, "
                    f"{mapping.source_column!r}"
                )

            seen_unique[mapping.semantic_slot] = (
                mapping.source_column
            )

        if (
            not math.isfinite(mapping.confidence)
            or not 0 <= mapping.confidence <= 1
        ):
            errors.append(
                f"Invalid confidence: "
                f"{mapping.source_column!r}"
            )

        if mapping.conflict and not mapping.needs_review:
            errors.append(
                f"Unreviewed conflict: "
                f"{mapping.source_column!r}"
            )

    return errors
