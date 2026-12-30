"""Manifest-aware profiling for Bronze datasets."""

from agent.harmonizer.profiler import profile_dataframe

from lakehouse.bronze_reader import (
    read_sample,
    DEFAULT_SAMPLE_ROWS,
)


def build_bronze_profile(df, metadata):
    """Combine sample statistics and full-dataset metadata."""

    total_rows = metadata["total_rows"]
    sample_rows = metadata["sample_rows"]

    if type(total_rows) is not int or total_rows <= 0:
        raise ValueError("Invalid total row count")

    if not 0 < sample_rows <= total_rows:
        raise ValueError("Invalid sample row count")

    if len(df) != sample_rows:
        raise ValueError("Sample row count mismatch")

    if list(df.columns) != metadata["columns"]:
        raise ValueError("Sample schema mismatch")

    profile = profile_dataframe(
        df,
        source_name=metadata["source"],
        sample_rows=sample_rows,
        total_row_count=total_rows,
    )

    profile.profile_version = 2
    profile.statistics_scope = "sample"
    profile.dataset_id = metadata["dataset_id"]
    profile.source_format = metadata["format"]
    profile.manifest_sha256 = metadata["manifest_sha256"]

    profile.sampling_strategy = (
        metadata["sampling"]["sampling_strategy"]
    )

    full_counts = metadata.get("non_null_counts")

    if full_counts is not None:

        if not isinstance(full_counts, dict):
            raise ValueError("Invalid non-null counts")

        if set(full_counts) != set(df.columns):
            raise ValueError("Inspection schema mismatch")

        for column in profile.columns:

            count = full_counts[column.name]

            if (
                type(count) is not int
                or not 0 <= count <= total_rows
            ):
                raise ValueError(
                    "Invalid inspection non-null count"
                )

            column.full_non_null_count = count

            column.full_null_rate = (
                total_rows - count
            ) / total_rows

    return profile


def profile_bronze_dataset(
    s3,
    source,
    batch_id,
    dataset_id=None,
    sample_rows=DEFAULT_SAMPLE_ROWS,
    *,
    sample_snapshot=None,
):
    """Read and profile a Bronze dataset without Spark."""

    df, metadata = read_sample(
        s3,
        source,
        batch_id,
        dataset_id=dataset_id,
        sample_rows=sample_rows,
        sample_snapshot=sample_snapshot,
    )

    profile = build_bronze_profile(
        df,
        metadata
    )

    return profile, metadata
