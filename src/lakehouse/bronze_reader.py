"""Manifest-driven Bronze dataset access for mapping proposals."""

from lakehouse import bronze, landing

SUPPORTED_FORMATS = frozenset({
    "csv",
    "json",
    "jsonl",
    "ndjson",
    "parquet",
})

DEFAULT_SAMPLE_ROWS = 1000
MAX_SAMPLE_ROWS = 5000
MAX_SAMPLE_BYTES = 32 * 1024 * 1024


def load_batch(s3, source, batch_id):
    return bronze.read_manifest(
        s3, source, batch_id
    )


def list_datasets(manifest):
    version = manifest["schema_version"]

    if version == 3:
        datasets = [
            dict(item)
            for item in manifest["datasets"]
        ]

        if manifest["dataset_count"] != len(datasets):
            raise RuntimeError("Dataset count mismatch")

    elif version == 2:
        datasets = []

        for index, file in enumerate(manifest["files"]):
            datasets.append({
                **file,
                "dataset_id": f"file-{index:04d}",
                "source_key": file["key"],
                "sheet": None,
            })

    else:
        raise RuntimeError(
            f"Unsupported manifest version: {version}"
        )

    if not datasets:
        raise RuntimeError("Batch contains no datasets")

    prefix = bronze.batch_prefix(
        manifest["source"],
        manifest["batch_id"]
    )

    seen_ids = set()
    seen_keys = set()
    total_records = 0

    for dataset in datasets:
        dataset_id = dataset["dataset_id"]
        key = dataset["key"]

        if dataset_id in seen_ids or key in seen_keys:
            raise RuntimeError("Duplicate dataset identity")

        seen_ids.add(dataset_id)
        seen_keys.add(key)

        if not key.startswith(prefix):
            raise RuntimeError("Invalid dataset key")

        if not dataset["source_key"].startswith(prefix):
            raise RuntimeError("Invalid source key")

        if dataset["format"] not in SUPPORTED_FORMATS:
            raise RuntimeError(
                f"Unsupported format: {dataset['format']}"
            )

        records = dataset["records"]

        if type(records) is not int or records <= 0:
            raise RuntimeError("Invalid dataset row count")

        columns = dataset["columns"]

        if (
            not isinstance(columns, list)
            or not columns
            or any(
                not isinstance(c, str) or not c
                for c in columns
            )
        ):
            raise RuntimeError("Invalid dataset columns")

        if len({c.casefold() for c in columns}) != len(columns):
            raise RuntimeError("Duplicate dataset columns")

        total_records += records

    if total_records != manifest["total_records"]:
        raise RuntimeError("Batch record count mismatch")

    return datasets


def select_dataset(manifest, dataset_id=None):
    datasets = list_datasets(manifest)

    if dataset_id is None:
        if len(datasets) != 1:
            raise ValueError(
                "Multiple datasets available; "
                "dataset_id must be specified"
            )

        return datasets[0]

    for dataset in datasets:
        if dataset["dataset_id"] == dataset_id:
            return dataset

    raise ValueError(
        f"Dataset not found: {dataset_id}"
    )


def verify_dataset(s3, dataset):
    bronze.verify_identity(s3, dataset)


def resolve_dataset(
    s3,
    source,
    batch_id,
    dataset_id=None
):
    manifest = load_batch(
        s3, source, batch_id
    )

    dataset = select_dataset(
        manifest, dataset_id
    )

    verify_dataset(s3, dataset)

    return {
        "manifest_version": manifest["schema_version"],
        "manifest_sha256": bronze.manifest_digest(manifest),
        "source": source,
        "batch_id": batch_id,
        "dataset": dataset,
    }


class BatchSampleSnapshot:
    """One authoritative metadata snapshot per proposal batch.

    Only metadata is retained. Each sample still validates the live Bronze
    object before and after reading it, including conditional/versioned GETs.
    """

    def __init__(self, s3, source, batch_id):
        self._s3 = s3
        self.source = source
        self.batch_id = batch_id
        self.manifest = load_batch(s3, source, batch_id)
        self.manifest_sha256 = bronze.manifest_digest(self.manifest)
        self.datasets = tuple(list_datasets(self.manifest))
        self._by_id = {item["dataset_id"]: item for item in self.datasets}

    def resolve(self, s3, source, batch_id, dataset_id):
        if (s3 is not self._s3 or source != self.source
                or batch_id != self.batch_id):
            raise ValueError("Sample snapshot identity mismatch")

        if dataset_id is None:
            if len(self.datasets) != 1:
                raise ValueError(
                    "Multiple datasets available; dataset_id must be specified"
                )
            dataset = self.datasets[0]
        else:
            if dataset_id not in self._by_id:
                raise ValueError(f"Dataset not found: {dataset_id}")
            dataset = self._by_id[dataset_id]

        return {
            "manifest_version": self.manifest["schema_version"],
            "manifest_sha256": self.manifest_sha256,
            "source": source,
            "batch_id": batch_id,
            "dataset": dataset,
        }

    def verify_current(self):
        current = load_batch(self._s3, self.source, self.batch_id)
        if bronze.manifest_digest(current) != self.manifest_sha256:
            raise RuntimeError("Bronze manifest changed during batch processing")


def get_s3_client():
    return landing.get_s3_client()


def validate_sample_rows(sample_rows):
    if (
        type(sample_rows) is not int
        or not 1 <= sample_rows <= MAX_SAMPLE_ROWS
    ):
        raise ValueError("Invalid sample row limit")


def object_read_args(dataset):
    args = {
        "Bucket": bronze.BUCKET,
        "Key": dataset["key"],
        "IfMatch": dataset["etag"],
    }

    if dataset.get("version_id") is not None:
        args["VersionId"] = dataset["version_id"]

    return args


class BoundedStream:
    """Limit the number of bytes consumed from an object."""

    def __init__(self, body, limit=MAX_SAMPLE_BYTES):
        self.body = body
        self.limit = limit
        self.bytes_read = 0

    def read(self, size=-1):
        if size == 0:
            return b""

        remaining = self.limit - self.bytes_read

        if size < 0:
            size = remaining + 1

        chunk = self.body.read(
            min(size, remaining + 1)
        )

        self.bytes_read += len(chunk)

        if self.bytes_read > self.limit:
            raise RuntimeError(
                "Sample byte budget exceeded"
            )

        return chunk

    def readable(self):
        return True


def sample_csv(stream, sample_rows):
    import pandas as pd

    return pd.read_csv(
        stream,
        nrows=sample_rows,
        dtype=str,
        keep_default_na=False,
        encoding="utf-8-sig",
        on_bad_lines="error",
    )


def sample_json(stream, sample_rows):
    import itertools
    import ijson
    import pandas as pd

    # Identify a top-level array or a single object.
    prefix = bytearray()

    while True:
        char = stream.read(1)

        if not char:
            raise RuntimeError("Empty JSON object")

        prefix.extend(char)

        if char not in b" \r\n\t":
            break

    class ReplayStream:
        def __init__(self, initial, source):
            self.initial = initial
            self.source = source

        def read(self, size=-1):
            if size == 0:
                return b""

            if size < 0:
                data = self.initial
                self.initial = b""
                return data + self.source.read()

            data = self.initial[:size]
            self.initial = self.initial[size:]

            if len(data) < size:
                data += self.source.read(size - len(data))

            return data

    reader = ReplayStream(bytes(prefix), stream)

    if char == b"[":
        iterator = ijson.items(reader, "item")
    elif char == b"{":
        iterator = ijson.items(reader, "")
    else:
        raise RuntimeError("Unsupported JSON structure")

    rows = list(
        itertools.islice(iterator, sample_rows)
    )

    if any(not isinstance(row, dict) for row in rows):
        raise RuntimeError("JSON rows must be objects")

    return pd.DataFrame.from_records(rows)


def sample_jsonl(stream, sample_rows):
    import json
    import pandas as pd

    rows = []
    pending = bytearray()
    max_line_bytes = 1024 * 1024

    def append_row(line):
        if len(line) > max_line_bytes:
            raise RuntimeError("JSONL record too large")

        if not line.strip():
            return

        row = json.loads(line)

        if not isinstance(row, dict):
            raise RuntimeError(
                "JSONL rows must be objects"
            )

        rows.append(row)

    while len(rows) < sample_rows:
        chunk = stream.read(64 * 1024)

        if not chunk:
            if pending:
                append_row(pending)
            break

        pending.extend(chunk)

        lines = pending.split(b"\n")
        pending = bytearray(lines.pop())

        for line in lines:
            append_row(line)

            if len(rows) >= sample_rows:
                break

        if len(rows) >= sample_rows:
            break

        if len(pending) > max_line_bytes:
            raise RuntimeError("JSONL record too large")

    return pd.DataFrame.from_records(rows)


def normalize_sample(df, dataset):
    import json
    import pandas as pd

    if df.empty:
        raise RuntimeError("Empty dataset sample")

    expected = dataset["columns"]

    unexpected = set(df.columns) - set(expected)

    if unexpected:
        raise RuntimeError(
            f"Unexpected sample columns: {unexpected}"
        )

    if dataset["format"] == "csv":
        if list(df.columns) != expected:
            raise RuntimeError("CSV schema mismatch")

    # JSON fields may be absent from the sampled rows.
    df = df.reindex(columns=expected)

    def normalize(value):
        if isinstance(value, (dict, list)):
            return json.dumps(
                value,
                ensure_ascii=False,
                default=str
            )

        if pd.isna(value):
            return None

        if isinstance(value, bool):
            return str(value).lower()

        return str(value)

    for column in expected:
        df[column] = df[column].map(normalize)

    return df


def read_stream_sample(
    s3,
    dataset,
    sample_rows=DEFAULT_SAMPLE_ROWS
):
    validate_sample_rows(sample_rows)
    verify_dataset(s3, dataset)

    readers = {
        "csv": sample_csv,
        "json": sample_json,
        "jsonl": sample_jsonl,
        "ndjson": sample_jsonl,
    }

    fmt = dataset["format"]

    if fmt not in readers:
        raise ValueError(
            f"Unsupported streaming format: {fmt}"
        )

    response = s3.get_object(
        **object_read_args(dataset)
    )

    body = response["Body"]

    try:
        stream = BoundedStream(body)

        df = readers[fmt](
            stream, sample_rows
        )

        bytes_read = stream.bytes_read

    finally:
        body.close()

    df = normalize_sample(df, dataset)

    if len(df) != min(
        sample_rows, dataset["records"]
    ):
        raise RuntimeError("Sample row count mismatch")

    return df, {
        "dataset_id": dataset["dataset_id"],
        "format": fmt,
        "sample_rows": len(df),
        "total_rows": dataset["records"],
        "bytes_read": bytes_read,
        "sampling_strategy": "head",
    }


def read_parquet_sample(
    s3,
    dataset,
    sample_rows=DEFAULT_SAMPLE_ROWS
):
    import pyarrow.parquet as pq

    from lakehouse.s3_range_reader import (
        S3RangeReader
    )

    validate_sample_rows(sample_rows)

    if dataset["format"] != "parquet":
        raise ValueError("Expected Parquet dataset")

    expected_rows = min(
        sample_rows,
        dataset["records"]
    )

    with S3RangeReader(
        s3,
        dataset,
        max_bytes=MAX_SAMPLE_BYTES
    ) as stream:

        parquet = pq.ParquetFile(
            stream,
            pre_buffer=False
        )

        try:
            if (
                parquet.metadata.num_rows
                != dataset["records"]
            ):
                raise RuntimeError(
                    "Parquet record count mismatch"
                )

            if (
                parquet.schema_arrow.names
                != dataset["columns"]
            ):
                raise RuntimeError(
                    "Parquet schema mismatch"
                )

            batches = parquet.iter_batches(
                batch_size=expected_rows,
                columns=dataset["columns"],
                use_threads=False
            )

            batch = next(batches, None)

            if batch is None:
                raise RuntimeError(
                    "Empty Parquet sample"
                )

            df = batch.to_pandas()

            metadata = {
                "dataset_id": dataset["dataset_id"],
                "format": "parquet",
                "sample_rows": len(df),
                "total_rows": dataset["records"],
                "bytes_read": stream.bytes_read,
                "range_requests": stream.requests,
                "sampling_strategy": "head",
            }

        finally:
            parquet.close()

    df = normalize_sample(df, dataset)

    if len(df) != expected_rows:
        raise RuntimeError(
            "Parquet sample row count mismatch"
        )

    return df, metadata


def read_sample(
    s3,
    source,
    batch_id,
    dataset_id=None,
    sample_rows=DEFAULT_SAMPLE_ROWS,
    *,
    sample_snapshot=None,
):
    """Unified bounded sample interface for mapping agents."""

    validate_sample_rows(sample_rows)

    if sample_snapshot is None:
        sample_snapshot = BatchSampleSnapshot(s3, source, batch_id)
    resolved = sample_snapshot.resolve(s3, source, batch_id, dataset_id)

    # Both leaf readers perform a live identity check before the first GET:
    # read_stream_sample directly, read_parquet_sample via S3RangeReader.
    # Do not repeat the same HEAD in the resolver.

    dataset = resolved["dataset"]

    if dataset["format"] == "parquet":

        df, sampling = read_parquet_sample(
            s3,
            dataset,
            sample_rows
        )

    else:

        df, sampling = read_stream_sample(
            s3,
            dataset,
            sample_rows
        )

    # Detect changes during sample extraction.
    verify_dataset(s3, dataset)

    metadata = {
        "manifest_version": resolved["manifest_version"],
        "manifest_sha256": resolved["manifest_sha256"],
        "source": source,
        "batch_id": batch_id,
        "dataset_id": dataset["dataset_id"],
        "bucket": bronze.BUCKET,
        "key": dataset["key"],
        "source_key": dataset["source_key"],
        "sheet": dataset.get("sheet"),
        "format": dataset["format"],
        "etag": dataset["etag"],
        "version_id": dataset.get("version_id"),
        "sha256": dataset["sha256"],
        "size_bytes": dataset["size_bytes"],
        "total_rows": dataset["records"],
        "sample_rows": len(df),
        "columns": list(df.columns),
        "schema": dataset.get("schema"),
        "non_null_counts": dataset.get("non_null_counts"),
        "sampling": sampling,
    }

    return df, metadata
