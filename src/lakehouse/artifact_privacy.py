"""Data minimization for persisted mapping proposals."""

from copy import deepcopy


PROFILE_POLICY_VERSION = 1

PROFILE_FIELDS = (
    "profile_version",
    "statistics_scope",
    "sampling_strategy",
    "dataset_id",
    "source_format",
    "manifest_sha256",
    "row_count",
    "sample_size",
)

COLUMN_FIELDS = (
    "name",
    "inferred_dtype",
    "row_count",
    "non_null_count",
    "null_rate",
    "unique_count",
    "unique_ratio",
    "int_ratio",
    "full_non_null_count",
    "full_null_rate",
)


def minimize_profile(profile):
    """Keep structural statistics, not raw patient values."""

    if not isinstance(profile, dict):
        raise ValueError("Invalid profile")

    columns = profile.get("columns")

    if not isinstance(columns, list) or not columns:
        raise ValueError("Invalid profile columns")

    result = {
        key: profile[key]
        for key in PROFILE_FIELDS
        if key in profile
    }

    result["source_name"] = "hospital_source"

    result["columns"] = []

    for column in columns:

        safe = {
            key: column[key]
            for key in COLUMN_FIELDS
            if key in column
        }

        if not safe.get("name"):
            raise ValueError("Missing column name")

        safe.update({
            "sample_values": [],
            "top_values": [],
            "numeric_stats": None,
            "regex_rates": {},
        })

        result["columns"].append(safe)

    result["pairwise_hints"] = {}

    return result


def prepare_storage_artifact(artifact):
    """Build a minimized copy for persistent storage."""

    from lakehouse.hashing import canonical_sha256

    if artifact.get("status") != "PENDING_REVIEW":
        raise ValueError("Invalid proposal status")

    if canonical_sha256(
        artifact["mapping_spec"]
    ) != artifact["mapping_sha256"]:
        raise ValueError("Mapping hash mismatch")

    stored = {
        key: value
        for key, value in artifact.items()
        if key not in ("profile", "mapping_spec")
    }

    stored["profile"] = minimize_profile(
        artifact["profile"]
    )

    stored["mapping_spec"] = deepcopy(
        artifact["mapping_spec"]
    )

    # Free-form explanations may contain source values.
    for mapping in stored["mapping_spec"]["mappings"]:

        mapping["explanation"] = (
            "Mapping proposal; review required before use"
        )

    # The persisted mapping differs from the original
    # because free-form explanations were removed.
    stored["original_mapping_sha256"] = (
        artifact["mapping_sha256"]
    )

    stored["mapping_sha256"] = canonical_sha256(
        stored["mapping_spec"]
    )

    stored["privacy"] = {
        "policy_version": PROFILE_POLICY_VERSION,
        "profile_minimized": True,
        "raw_sample_values_removed": True,
        "top_values_removed": True,
        "numeric_stats_removed": True,
        "pairwise_hints_removed": True,
        "free_text_explanations_removed": True,
        "fully_anonymized": False,
    }

    return stored
