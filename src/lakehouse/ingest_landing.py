import argparse
import subprocess

from pathlib import Path
from time import perf_counter

from lakehouse import landing, bronze
from lakehouse.batch_lock import batch_lock
from lakehouse.excel_storage import prepare_excel
from lakehouse.dataset_publication import (
    publish_datasets,
    verify_ready_objects
)


ROOT = Path(__file__).resolve().parents[2]

SPARK_RUNNER = (
    ROOT / "src/lakehouse/run_spark.sh"
)

SUPPORTED_FORMATS = frozenset({
    "csv",
    "json",
    "jsonl",
    "ndjson",
    "xlsx"
})


def reusable_inspection(
    s3,
    prefix,
    prepared,
    contract
):
    key = prefix + "inspection.json"

    if not bronze.object_exists(s3, key):
        return None

    report = bronze.read_json(s3, key)

    if (
        report.get("schema_version") != 2
        or report.get("status") != "PASS"
        or report.get("source") != prepared["source"]
        or report.get("batch_id") != prepared["batch_id"]
        or report.get("prepared_sha256")
        != bronze.manifest_digest(prepared)
        or report.get("datasets_sha256")
        != bronze.manifest_digest(contract)
    ):
        return None

    datasets = report.get("datasets", [])
    expected = {
        d["dataset_id"]: d for d in contract["datasets"]
    }

    ids = [d.get("dataset_id") for d in datasets]

    if len(ids) != len(expected) or set(ids) != set(expected):
        print("WARN INVALID CACHED INSPECTION: rebuilding")
        return None

    for dataset in datasets:
        item = expected[dataset["dataset_id"]]
        if any(
            dataset.get(field) != item.get(field)
            for field in ("key", "source_key", "format", "sheet")
        ):
            print("WARN CACHED DATASET IDENTITY MISMATCH")
            return None

    return report


def ingest_batch(source, batch_id):
    with batch_lock(source, batch_id):
        return _ingest_batch(source, batch_id)


def _ingest_batch(source, batch_id):
    started = perf_counter()

    prefix = bronze.batch_prefix(source, batch_id)

    s3 = landing.get_s3_client()

    original = landing.read_manifest(
        s3, source, batch_id
    )

    landing_digest = bronze.manifest_digest(
        original
    )

    # Fast path: already published.
    if bronze.batch_ready(s3, source, batch_id):

        manifest = bronze.read_manifest(
            s3, source, batch_id
        )

        if manifest["landing_sha256"] != landing_digest:
            raise RuntimeError(
                "Landing manifest changed"
            )

        verify_ready_objects(s3, manifest)

        print("BATCH ALREADY READY")
        print("SPARK EXECUTION: SKIPPED")
        print("INGESTION: SUCCESS")

        return manifest

    # Validate before writing any Bronze objects.
    for file in original["files"]:

        name = file["name"]

        fmt = landing.detect_format(name)

        if fmt not in SUPPORTED_FORMATS:
            raise ValueError(
                f"Unsupported ingestion format: {fmt}"
            )

        if any(c in name for c in "*?[]{}#%"):
            raise ValueError(
                f"Unsafe source filename: {name}"
            )

    print("STAGE 1: BRONZE PREPARE", flush=True)

    prepared = bronze.prepare_batch(
        s3, source, batch_id, original=original
    )

    if prepared["status"] != "PREPARED":
        raise RuntimeError(
            "Unexpected prepared status"
        )

    print("STAGE 2: DATASET PREPARE", flush=True)

    contract = prepare_excel(
        s3, prepared
    )

    print(
        "DATASETS:",
        contract["dataset_count"]
    )

    print("STAGE 3: SPARK INSPECTION", flush=True)

    report = reusable_inspection(
        s3,
        prefix,
        prepared,
        contract
    )

    if report is None:

        subprocess.run(
            [
                "bash",
                str(SPARK_RUNNER),
                "inspect_source.py",
                "--source", source,
                "--batch-id", batch_id,
                "--datasets"
            ],
            cwd=ROOT,
            check=True
        )

        report = bronze.read_json(
            s3, prefix + "inspection.json"
        )

    else:
        print("INSPECTION REPORT REUSED")
        print("SPARK EXECUTION: SKIPPED")

    print("STAGE 4: BRONZE PUBLICATION", flush=True)

    manifest = publish_datasets(
        s3,
        source,
        batch_id,
        report
    )

    elapsed = perf_counter() - started

    print("BATCH ID:", batch_id)
    print("SOURCE:", source)
    print("FILES:", manifest["file_count"])
    print("DATASETS:", manifest["dataset_count"])
    print("RECORDS:", manifest["total_records"])
    print("STATUS:", manifest["status"])
    print("ELAPSED SECONDS:", round(elapsed, 3))
    print("INGESTION: SUCCESS")

    return manifest


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source",
        required=True
    )

    parser.add_argument(
        "--batch-id",
        required=True
    )

    args = parser.parse_args()

    ingest_batch(
        args.source,
        args.batch_id
    )


if __name__ == "__main__":
    main()
