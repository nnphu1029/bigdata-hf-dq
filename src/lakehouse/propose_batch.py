"""Unified entry point for Bronze batch mapping proposals."""

import argparse
import json
import uuid

from dotenv import load_dotenv

from lakehouse import bronze_reader
from lakehouse import mapping_storage as storage
from lakehouse import mapping_publication as publication

from lakehouse.batch_lock import batch_lock
from lakehouse.batch_proposer import propose_batch

from lakehouse.hashing import canonical_sha256

from lakehouse.propose_harmonization import (
    MODES,
)

from agent.harmonizer.orchestrator import (
    create_orchestrator_from_env,
)


def prefix_occupied(s3, prefix):

    result = s3.list_objects_v2(
        Bucket=storage.BUCKET,
        Prefix=prefix,
        MaxKeys=1,
    )

    return bool(result.get("Contents"))


def cleanup_incomplete(
    s3,
    source,
    batch_id,
    proposal_id,
):

    if publication.proposal_ready(
        s3, source, batch_id, proposal_id
    ):
        raise RuntimeError(
            "Refusing to delete published proposal"
        )

    prefix = storage.proposal_prefix(
        source,
        batch_id,
        proposal_id,
    )

    removed = 0

    # Re-list after each page to avoid pagination
    # problems while deleting objects.
    while True:

        response = s3.list_objects_v2(
            Bucket=storage.BUCKET,
            Prefix=prefix,
            MaxKeys=1000,
        )

        objects = response.get("Contents", [])

        if not objects:
            break

        if publication.proposal_ready(
            s3, source, batch_id, proposal_id
        ):
            raise RuntimeError(
                "Proposal became published during cleanup"
            )

        result = s3.delete_objects(
            Bucket=storage.BUCKET,
            Delete={
                "Objects": [
                    {"Key": item["Key"]}
                    for item in objects
                ],
                "Quiet": True,
            },
        )

        if result.get("Errors"):
            raise RuntimeError(
                "Incomplete proposal cleanup failed"
            )

        removed += len(objects)

    print(
        "INCOMPLETE OBJECTS REMOVED:",
        removed,
        flush=True,
    )


def verify_existing(
    s3,
    source,
    batch_id,
    proposal_id,
    mode,
    sample_rows,
):

    index = publication.read_published_index(
        s3,
        source,
        batch_id,
        proposal_id,
    )

    manifest = bronze_reader.load_batch(
        s3,
        source,
        batch_id,
    )

    if index["manifest_sha256"] != canonical_sha256(
        manifest
    ):
        raise RuntimeError("Bronze manifest changed")

    if index["mode"] != mode:
        raise RuntimeError("Proposal mode mismatch")

    datasets = {
        d["dataset_id"]: d
        for d in bronze_reader.list_datasets(manifest)
    }

    entries = {
        d["dataset_id"]: d
        for d in index["datasets"]
    }

    if (
        len(entries) != index["dataset_count"]
        or set(entries) != set(datasets)
    ):
        raise RuntimeError("Published dataset mismatch")

    for dataset_id, dataset in datasets.items():

        item = entries[dataset_id]

        if item["sample_rows"] != min(
            sample_rows,
            dataset["records"],
        ):
            raise RuntimeError(
                "Proposal sample size mismatch"
            )

        artifact = storage.read_mapping_artifact(
            s3,
            item["artifact"],
        )

        identity = artifact["source"]

        if not all((
            artifact["batch_proposal_id"] == proposal_id,
            artifact["batch_id"] == batch_id,
            identity["source"] == source,
            identity["dataset_id"] == dataset_id,
            identity["manifest_sha256"]
                == index["manifest_sha256"],
            identity["key"] == dataset["key"],
            identity["etag"] == dataset["etag"],
            identity.get("version_id")
                == dataset.get("version_id"),
            identity["sha256"] == dataset["sha256"],
        )):
            raise RuntimeError(
                "Published artifact identity mismatch"
            )

        bronze_reader.verify_dataset(s3, dataset)

        del artifact

    print("PUBLISHED PROPOSAL REUSED")
    print("AGENT EXECUTION: SKIPPED")

    return index


def execute(
    s3,
    source,
    batch_id,
    *,
    proposal_id=None,
    mode="heuristic",
    sample_rows=1000,
    dry_run=False,
    recover_incomplete=False,
):

    if proposal_id is None:
        proposal_id = uuid.uuid4().hex

    if mode not in MODES:
        raise ValueError("Invalid mapping mode")

    bronze_reader.validate_sample_rows(sample_rows)

    prefix = storage.proposal_prefix(
        source,
        batch_id,
        proposal_id,
    )

    if dry_run:

        agent = create_orchestrator_from_env()

        return propose_batch(
            s3,
            agent,
            source,
            batch_id,
            proposal_id=proposal_id,
            mode=mode,
            sample_rows=sample_rows,
        )

    # Reuse the existing per-batch local lock.
    with batch_lock(source, batch_id):

        if publication.proposal_ready(
            s3, source, batch_id, proposal_id
        ):

            return verify_existing(
                s3,
                source,
                batch_id,
                proposal_id,
                mode,
                sample_rows,
            )

        if prefix_occupied(s3, prefix):

            if not recover_incomplete:
                raise RuntimeError(
                    "Incomplete proposal exists; "
                    "explicit recovery required"
                )

            cleanup_incomplete(
                s3,
                source,
                batch_id,
                proposal_id,
            )

        agent = create_orchestrator_from_env()

        receipts = []

        def persist(artifact):

            receipt = storage.store_mapping_artifact(
                s3,
                artifact,
            )

            receipts.append(receipt)

        try:

            summary = propose_batch(
                s3,
                agent,
                source,
                batch_id,
                proposal_id=proposal_id,
                mode=mode,
                sample_rows=sample_rows,
                on_proposal=persist,
            )

            return publication.publish_proposal(
                s3,
                summary,
                receipts,
            )

        except Exception:

            # Preserve incomplete objects for diagnosis.
            # Never delete automatically after an error:
            # publication may have succeeded before
            # the final read-back failed.
            print(
                "PROPOSAL EXECUTION FAILED:",
                proposal_id,
                flush=True,
            )

            raise


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True)
    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--proposal-id")
    parser.add_argument(
        "--mode",
        choices=MODES,
        default="heuristic",
    )
    parser.add_argument(
        "--sample-rows",
        type=int,
        default=1000,
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
    )
    parser.add_argument(
        "--recover-incomplete",
        action="store_true",
    )

    args = parser.parse_args()

    load_dotenv()

    s3 = bronze_reader.get_s3_client()

    result = execute(
        s3,
        args.source,
        args.batch_id,
        proposal_id=args.proposal_id,
        mode=args.mode,
        sample_rows=args.sample_rows,
        dry_run=args.dry_run,
        recover_incomplete=args.recover_incomplete,
    )

    print("\n========== BATCH PROPOSAL ==========")

    for key in (
        "source",
        "batch_id",
        "batch_proposal_id",
        "mode",
        "dataset_count",
        "completed_datasets",
        "total_rows",
        "total_sample_rows",
        "total_columns",
        "total_needs_review",
        "total_conflicts",
        "status",
    ):
        print(f"{key.upper()}: {result[key]}")

    if args.dry_run:
        print("PERSISTENCE: SKIPPED")
    else:
        print("PUBLICATION: SUCCESS")

    print("BATCH PROPOSAL: SUCCESS")


if __name__ == "__main__":
    main()
