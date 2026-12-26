"""Conservative profile sanitization for remote AI backends."""

from .models import TableProfile


SAFE_TOKENS = frozenset({
    "nam", "nu", "nữ",
    "male", "female",
    "m", "f",
    "0", "1", "2",
    "0.0", "1.0", "2.0",
    "%",
    "pg/ml",
    "ng/l",
    "mg/dl",
    "umol/l",
    "µmol/l",
    "μmol/l",
    "mmol/l",
    "meq/l",
    "/min",
    "bpm",
    "mmhg",
})


def sanitize_profile(
    profile: TableProfile,
    *,
    min_sample_rows: int = 20,
) -> TableProfile:
    """Remove raw values before remote serialization.

    This is data minimization, not full anonymization.
    """

    if min_sample_rows < 20:
        raise ValueError(
            "Minimum sample threshold must be >= 20"
        )

    if profile.sample_size < min_sample_rows:
        raise ValueError(
            "Sample too small for remote AI profiling"
        )

    safe = profile.model_copy(deep=True)

    safe.source_name = "hospital_source"
    safe.dataset_id = None
    safe.source_format = None
    safe.manifest_sha256 = None

    for column in safe.columns:

        column.sample_values = []

        column.full_non_null_count = None
        column.full_null_rate = None

        column.numeric_stats = None

        if column.non_null_count < min_sample_rows:

            column.top_values = []
            column.regex_rates = {}

        else:

            column.top_values = [
                value
                for value in column.top_values
                if value.strip().lower() in SAFE_TOKENS
            ]

    # Pairwise hints may expose relationships derived
    # from small overlapping patient populations.
    safe.pairwise_hints = {}

    return safe


def build_remote_state(profile: TableProfile) -> str:
    import os

    if os.getenv("MEDHARMONIQ_ALLOW_REMOTE_AI", "0") != "1":
        raise PermissionError(
            "Remote AI transmission is disabled"
        )

    safe = sanitize_profile(profile)

    return safe.to_compact_state_text()
