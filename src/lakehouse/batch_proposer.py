"""Sequential mapping proposals for a complete Bronze batch."""

import time
import uuid

from datetime import datetime, timezone

from lakehouse import bronze_reader

from lakehouse.hashing import canonical_sha256

from lakehouse.propose_harmonization import (
    propose_dataset,
    MODES,
)


def propose_batch(
    s3,
    agent,
    source,
    batch_id,
    *,
    mode="heuristic",
    sample_rows=1000,
    on_proposal=None,
    proposal_id=None,
):
    """Process each dataset independently.

    Retain only lightweight summaries in memory.
    An optional callback consumes each complete artifact.
    """

    if mode not in MODES:
        raise ValueError("Invalid mapping mode")

    bronze_reader.validate_sample_rows(sample_rows)

    t0 = time.perf_counter()

    manifest = bronze_reader.load_batch(
        s3,
        source,
        batch_id,
    )

    manifest_hash = canonical_sha256(manifest)

    datasets = bronze_reader.list_datasets(manifest)

    if proposal_id is None:
        proposal_id = uuid.uuid4().hex

    from lakehouse.mapping_storage import validate_id

    validate_id(proposal_id, "proposal ID")

    results = []

    total_rows = 0
    total_sample_rows = 0
    total_columns = 0
    total_needs_review = 0
    total_conflicts = 0

    for index, dataset in enumerate(datasets, start=1):

        dataset_id = dataset["dataset_id"]

        print(
            f"DATASET {index}/{len(datasets)}:",
            dataset_id,
            flush=True,
        )

        try:
            artifact = propose_dataset(
                s3,
                agent,
                source,
                batch_id,
                dataset_id=dataset_id,
                sample_rows=sample_rows,
                mode=mode,
                expected_total_rows=dataset["records"],
            )

            identity = artifact["source"]

            if identity["manifest_sha256"] != manifest_hash:
                raise RuntimeError(
                    "Bronze manifest changed during proposal"
                )

            if identity["dataset_id"] != dataset_id:
                raise RuntimeError(
                    "Dataset identity mismatch"
                )

            if identity["key"] != dataset["key"]:
                raise RuntimeError(
                    "Dataset key mismatch"
                )

            if identity["etag"] != dataset["etag"]:
                raise RuntimeError(
                    "Dataset ETag mismatch"
                )

            mappings = artifact["mapping_spec"]["mappings"]

            review_count = sum(
                m["needs_review"] for m in mappings
            )

            conflict_count = sum(
                m["conflict"] for m in mappings
            )

            artifact["batch_proposal_id"] = proposal_id

            result = {
                "dataset_id": dataset_id,
                "run_id": artifact["run_id"],
                "format": identity["format"],
                "source_key": identity["source_key"],
                "sheet": identity["sheet"],
                "total_rows": identity["total_rows"],
                "sample_rows": identity["sample_rows"],
                "column_count": len(mappings),
                "needs_review": review_count,
                "conflicts": conflict_count,
                "mapping_sha256": artifact["mapping_sha256"],
                "status": "PENDING_REVIEW",
            }

            if on_proposal is not None:
                on_proposal(artifact)

            results.append(result)

            total_rows += identity["total_rows"]
            total_sample_rows += identity["sample_rows"]
            total_columns += len(mappings)
            total_needs_review += review_count
            total_conflicts += conflict_count

            print(
                "DATASET SUCCESS:",
                dataset_id,
                f"columns={len(mappings)}",
                f"review={review_count}",
                flush=True,
            )

            # Release the full artifact before the next dataset.
            del mappings
            del identity
            del artifact

        except Exception as exc:
            raise RuntimeError(
                f"Batch proposal failed at dataset "
                f"{dataset_id}; "
                f"completed={len(results)}/{len(datasets)}"
            ) from exc

    current_manifest = bronze_reader.load_batch(
        s3,
        source,
        batch_id,
    )

    if canonical_sha256(current_manifest) != manifest_hash:
        raise RuntimeError(
            "Bronze manifest changed during batch processing"
        )

    if total_rows != manifest["total_records"]:
        raise RuntimeError("Batch row count mismatch")

    if len(results) != len(datasets):
        raise RuntimeError("Incomplete batch proposal")

    return {
        "format_version": 1,
        "batch_proposal_id": proposal_id,
        "batch_id": batch_id,
        "source": source,
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "manifest_version": manifest["schema_version"],
        "manifest_sha256": manifest_hash,
        "mode": mode,
        "status": "PENDING_REVIEW",
        "dataset_count": len(datasets),
        "completed_datasets": len(results),
        "total_rows": total_rows,
        "total_sample_rows": total_sample_rows,
        "total_columns": total_columns,
        "total_needs_review": total_needs_review,
        "total_conflicts": total_conflicts,
        "review_rate": round(
            total_needs_review / max(total_columns, 1),
            6,
        ),
        "elapsed_seconds": round(
            time.perf_counter() - t0,
            3,
        ),
        "datasets": results,
    }
