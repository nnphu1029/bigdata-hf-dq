"""Publication protocol for complete mapping proposals."""

import json

from datetime import datetime, timezone

from lakehouse import bronze_reader
from lakehouse import mapping_storage as storage

from lakehouse.hashing import canonical_sha256


INDEX_VERSION = 1
MAX_MARKER_BYTES = 64 * 1024


def publication_keys(source, batch_id, proposal_id):

    prefix = storage.proposal_prefix(
        source,
        batch_id,
        proposal_id,
    )

    return (
        prefix + "index.json",
        prefix + "_SUCCESS",
    )


def proposal_ready(
    s3,
    source,
    batch_id,
    proposal_id,
):

    _, marker_key = publication_keys(
        source,
        batch_id,
        proposal_id,
    )

    result = s3.list_objects_v2(
        Bucket=storage.BUCKET,
        Prefix=marker_key,
        MaxKeys=1,
    )

    return any(
        item["Key"] == marker_key
        for item in result.get("Contents", [])
    )


def build_index(s3, summary, receipts):

    source = summary["source"]
    batch_id = summary["batch_id"]
    proposal_id = summary["batch_proposal_id"]

    if summary["status"] != "PENDING_REVIEW":
        raise ValueError("Invalid summary status")

    manifest = bronze_reader.load_batch(
        s3,
        source,
        batch_id,
    )

    manifest_hash = canonical_sha256(manifest)

    if summary["manifest_sha256"] != manifest_hash:
        raise RuntimeError("Bronze manifest changed")

    datasets = bronze_reader.list_datasets(manifest)

    expected = {
        d["dataset_id"]: d
        for d in datasets
    }

    proposed = {
        d["dataset_id"]: d
        for d in summary["datasets"]
    }

    by_id = {
        r["dataset_id"]: r
        for r in receipts
    }

    count = len(expected)

    if not (
        len(receipts)
        == len(by_id)
        == len(summary["datasets"])
        == len(proposed)
        == summary["dataset_count"]
        == summary["completed_datasets"]
        == count
    ):
        raise ValueError("Incomplete or duplicate proposals")

    if set(expected) != set(by_id):
        raise ValueError("Missing or unexpected receipts")

    if set(expected) != set(proposed):
        raise ValueError("Dataset summary mismatch")

    entries = []

    total_rows = 0
    total_samples = 0
    total_columns = 0
    total_review = 0
    total_conflicts = 0
    total_bytes = 0

    for dataset_id, dataset in expected.items():

        receipt = by_id[dataset_id]
        item = proposed[dataset_id]

        if not all((
            receipt["source"] == source,
            receipt["batch_id"] == batch_id,
            receipt["batch_proposal_id"] == proposal_id,
            receipt["run_id"] == item["run_id"],
            receipt["original_mapping_sha256"]
                == item["mapping_sha256"],
        )):
            raise ValueError("Receipt identity mismatch")

        artifact = storage.read_mapping_artifact(
            s3,
            receipt,
        )

        identity = artifact["source"]

        if not all((
            identity["manifest_sha256"] == manifest_hash,
            identity["key"] == dataset["key"],
            identity["etag"] == dataset["etag"],
            identity.get("version_id")
                == dataset.get("version_id"),
            identity["sha256"] == dataset["sha256"],
            identity["total_rows"] == dataset["records"],
            identity["columns"] == dataset["columns"],
        )):
            raise RuntimeError("Bronze identity mismatch")

        bronze_reader.verify_dataset(s3, dataset)

        mappings = artifact["mapping_spec"]["mappings"]

        review_count = sum(
            m["needs_review"] for m in mappings
        )

        conflict_count = sum(
            m["conflict"] for m in mappings
        )

        if not all((
            item["total_rows"] == identity["total_rows"],
            item["sample_rows"] == identity["sample_rows"],
            item["column_count"] == len(mappings),
            item["needs_review"] == review_count,
            item["conflicts"] == conflict_count,
        )):
            raise RuntimeError("Proposal statistics mismatch")

        entries.append({
            **item,
            "mapping_sha256": receipt["mapping_sha256"],
            "original_mapping_sha256": (
                receipt["original_mapping_sha256"]
            ),
            "artifact": receipt,
        })

        total_rows += identity["total_rows"]
        total_samples += identity["sample_rows"]
        total_columns += len(mappings)
        total_review += review_count
        total_conflicts += conflict_count
        total_bytes += receipt["size_bytes"]

        del mappings
        del artifact

    if not all((
        total_rows == manifest["total_records"],
        total_rows == summary["total_rows"],
        total_samples == summary["total_sample_rows"],
        total_columns == summary["total_columns"],
        total_review == summary["total_needs_review"],
        total_conflicts == summary["total_conflicts"],
    )):
        raise RuntimeError("Batch statistics mismatch")

    current = bronze_reader.load_batch(
        s3,
        source,
        batch_id,
    )

    if canonical_sha256(current) != manifest_hash:
        raise RuntimeError("Bronze manifest changed")

    return {
        "schema_version": INDEX_VERSION,
        "source": source,
        "batch_id": batch_id,
        "batch_proposal_id": proposal_id,
        "manifest_version": manifest["schema_version"],
        "manifest_sha256": manifest_hash,
        "mode": summary["mode"],
        "status": "PENDING_REVIEW",
        "dataset_count": count,
        "completed_datasets": count,
        "total_rows": total_rows,
        "total_sample_rows": total_samples,
        "total_columns": total_columns,
        "total_needs_review": total_review,
        "total_conflicts": total_conflicts,
        "total_artifact_bytes": total_bytes,
        "review_rate": round(
            total_review / max(total_columns, 1),
            6,
        ),
        "created_at": summary["created_at"],
        "published_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "datasets": entries,
    }


def publish_proposal(s3, summary, receipts):

    source = summary["source"]
    batch_id = summary["batch_id"]
    proposal_id = summary["batch_proposal_id"]

    if proposal_ready(
        s3, source, batch_id, proposal_id
    ):
        raise RuntimeError("Proposal already published")

    index = build_index(
        s3,
        summary,
        receipts,
    )

    index_key, marker_key = publication_keys(
        source,
        batch_id,
        proposal_id,
    )

    index_receipt = storage.write_immutable_json(
        s3,
        index_key,
        index,
    )

    marker = {
        "schema_version": INDEX_VERSION,
        "source": source,
        "batch_id": batch_id,
        "batch_proposal_id": proposal_id,
        "dataset_count": index["dataset_count"],
        "index": index_receipt,
        "published_at": index["published_at"],
    }

    storage.write_immutable_json(
        s3,
        marker_key,
        marker,
    )

    return read_published_index(
        s3,
        source,
        batch_id,
        proposal_id,
    )


def read_published_index(
    s3,
    source,
    batch_id,
    proposal_id,
):

    if not proposal_ready(
        s3, source, batch_id, proposal_id
    ):
        raise RuntimeError("Proposal not published")

    index_key, marker_key = publication_keys(
        source,
        batch_id,
        proposal_id,
    )

    response = s3.get_object(
        Bucket=storage.BUCKET,
        Key=marker_key,
    )

    body = response["Body"]

    try:
        size = response["ContentLength"]

        if not 0 < size <= MAX_MARKER_BYTES:
            raise RuntimeError("Invalid marker size")

        payload = body.read(size + 1)

    finally:
        body.close()

    if len(payload) != size:
        raise RuntimeError("Marker size mismatch")

    marker = json.loads(payload)

    if not all((
        marker["schema_version"] == INDEX_VERSION,
        marker["source"] == source,
        marker["batch_id"] == batch_id,
        marker["batch_proposal_id"] == proposal_id,
        marker["index"]["key"] == index_key,
    )):
        raise RuntimeError("Invalid publication marker")

    index = storage.read_verified_json(
        s3,
        marker["index"],
    )

    if not all((
        index["schema_version"] == INDEX_VERSION,
        index["source"] == source,
        index["batch_id"] == batch_id,
        index["batch_proposal_id"] == proposal_id,
        index["status"] == "PENDING_REVIEW",
        index["dataset_count"]
            == marker["dataset_count"],
        index["dataset_count"]
            == index["completed_datasets"],
        index["dataset_count"]
            == len(index["datasets"]),
    )):
        raise RuntimeError("Invalid published index")

    return index
