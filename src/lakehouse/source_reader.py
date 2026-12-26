from pathlib import PurePosixPath

from pyspark.sql import functions as F
from pyspark.sql.types import StringType


SUPPORTED_NATIVE_FORMATS = frozenset({
    "csv",
    "json",
    "jsonl",
    "ndjson",
    "parquet",
})


def detect_source_format(path):
    suffix = PurePosixPath(path).suffix.lower()

    fmt = suffix.lstrip(".")

    if fmt not in SUPPORTED_NATIVE_FORMATS:
        raise ValueError(
            f"Unsupported native format: {fmt}"
        )

    return fmt


def quote_column(name):
    return "`" + name.replace("`", "``") + "`"


def read_source(
    spark,
    paths,
    *,
    source_format=None,
    multiline=None,
    schema=None,
    normalize_strings=False
):
    if isinstance(paths, str):
        paths = [paths]
    else:
        paths = list(paths)

    if not paths:
        raise ValueError("No source files")

    formats = {
        detect_source_format(path)
        for path in paths
    }

    if len(formats) != 1:
        raise ValueError(
            "Read one format at a time"
        )

    detected = next(iter(formats))

    fmt = source_format or detected

    if fmt != detected:
        raise ValueError(
            "Source format does not match extension"
        )

    reader = spark.read.option(
        "mode", "FAILFAST"
    )

    if schema is not None:
        reader = reader.schema(schema)

    if fmt == "csv":
        reader = (
            reader
            .option("header", "true")
            .option("inferSchema", "false")
            .option("enforceSchema", "false")
            .option("multiLine",
                    str(bool(multiline)).lower())
        )

        df = reader.csv(paths)

    elif fmt == "parquet":
        df = reader.parquet(*paths)

    elif fmt in {"json", "jsonl", "ndjson"}:
        if multiline is None:
            multiline = fmt == "json"

        reader = (
            reader
            .option(
                "multiLine",
                str(multiline).lower()
            )
            .option("primitivesAsString", "true")
        )

        df = reader.json(paths)

    else:
        raise ValueError(
            f"Unsupported format: {fmt}"
        )

    if not df.columns:
        raise ValueError(
            "Source has no columns"
        )

    if normalize_strings:
        df = df.select(*[
            (
                F.col(quote_column(field.name))
                .cast(StringType())
                .alias(field.name)
            )
            for field in df.schema.fields
        ])

    return df
