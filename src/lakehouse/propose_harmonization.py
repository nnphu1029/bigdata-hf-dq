"""Manifest-aware mapping proposal for Bronze datasets."""

import argparse
import hashlib
import json
import os
import uuid

from datetime import datetime, timezone

from dotenv import load_dotenv

from lakehouse import bronze_reader
from lakehouse.bronze_profiler import profile_bronze_dataset

from agent.harmonizer.orchestrator import (
    create_orchestrator_from_env,
)

from agent.harmonizer.proposal_validator import (
    validate_proposal,
)


MODES = (
    "heuristic",
    "decision_only",
    "llm_only",
    "hybrid",
)


from lakehouse.hashing import canonical_sha256


def propose_dataset(
    s3,
    agent,
    source,
    batch_id,
    *,
    dataset_id=None,
    sample_rows=1000,
    mode="heuristic",
    expected_total_rows=None,
    sample_snapshot=None,
):
    """Generate and validate a proposal without publishing."""

    if mode not in MODES:
        raise ValueError("Invalid mapping mode")

    profile, metadata = profile_bronze_dataset(
        s3,
        source,
        batch_id,
        dataset_id=dataset_id,
        sample_rows=sample_rows,
        sample_snapshot=sample_snapshot,
    )

    if expected_total_rows is not None:
        if metadata["total_rows"] != expected_total_rows:
            raise ValueError("Total row count mismatch")

    if mode in ("hybrid", "llm_only"):
        if agent.llm_backend is None:
            raise RuntimeError(
                "System 2 backend is not configured"
            )

    if os.getenv("MEDHARMONIQ_ALLOW_REMOTE_AI", "0") != "1":

        if mode in ("hybrid", "llm_only"):
            raise PermissionError(
                "Remote AI is disabled"
            )

        if (
            mode == "decision_only"
            and agent.decision_backend.name != "heuristic"
        ):
            raise PermissionError(
                "Remote decision backend is disabled"
            )

    spec = agent.propose_mapping(
        profile,
        mode=mode,
    )

    columns = metadata["columns"]

    errors = validate_proposal(
        spec,
        columns,
    )

    if errors:
        raise ValueError("\n".join(errors))

    mapping = spec.model_dump(mode="json")

    artifact = {
        "format_version": 1,
        "batch_id": batch_id,
        "run_id": uuid.uuid4().hex,
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "status": "PENDING_REVIEW",
        "source": {
            "bucket": metadata["bucket"],
            "key": metadata["key"],
            "etag": metadata["etag"],
            "version_id": metadata["version_id"],
            "total_rows": metadata["total_rows"],
            "sample_rows": metadata["sample_rows"],
            "columns": columns,

            # Extended Bronze dataset identity.
            "source": source,
            "dataset_id": metadata["dataset_id"],
            "source_key": metadata["source_key"],
            "sheet": metadata["sheet"],
            "format": metadata["format"],
            "sha256": metadata["sha256"],
            "size_bytes": metadata["size_bytes"],
            "manifest_version": metadata["manifest_version"],
            "manifest_sha256": metadata["manifest_sha256"],
            "sampling": metadata["sampling"],
        },
        "mapping_sha256": canonical_sha256(mapping),
        "profile": profile.model_dump(mode="json"),
        "mapping_spec": mapping,
    }

    return artifact


def publish_proposal(s3, artifact):
    """Persist an individual pending-review proposal."""

    batch_id = artifact["batch_id"]
    run_id = artifact["run_id"]

    output_key = (
        f"harmonization/batch_id={batch_id}/"
        f"run_id={run_id}/mapping.json"
    )

    s3.put_object(
        Bucket="silver",
        Key=output_key,
        Body=json.dumps(
            artifact,
            ensure_ascii=False,
            indent=2,
        ).encode("utf-8"),
        ContentType="application/json",
        IfNoneMatch="*",
    )

    return f"s3a://silver/{output_key}"


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--batch-id", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--dataset-id")
    parser.add_argument("--sample-rows", type=int, default=1000)

    # Optional backward-compatible argument.
    parser.add_argument("--total-rows", type=int)

    parser.add_argument("--mode", choices=MODES)
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    load_dotenv(".env")

    mode = args.mode or os.getenv(
        "HARMONIZER_MODE",
        "heuristic",
    )

    s3 = bronze_reader.get_s3_client()

    agent = create_orchestrator_from_env()

    artifact = propose_dataset(
        s3,
        agent,
        args.source,
        args.batch_id,
        dataset_id=args.dataset_id,
        sample_rows=args.sample_rows,
        mode=mode,
        expected_total_rows=args.total_rows,
    )

    mappings = artifact["mapping_spec"]["mappings"]

    print("SOURCE:", args.source)
    print("BATCH ID:", args.batch_id)
    print("DATASET ID:", artifact["source"]["dataset_id"])
    print("FORMAT:", artifact["source"]["format"])
    print("TOTAL ROWS:", artifact["source"]["total_rows"])
    print("SAMPLE ROWS:", artifact["source"]["sample_rows"])
    print("MODE:", mode)
    print("MAPPED COLUMNS:", len(mappings))

    print(
        "NEEDS REVIEW:",
        sum(m["needs_review"] for m in mappings),
    )

    print("MAPPING SHA256:", artifact["mapping_sha256"])
    print("STATUS:", artifact["status"])

    print(
        "METRICS:",
        json.dumps(
            artifact["mapping_spec"]["metrics"],
            ensure_ascii=False,
        ),
    )

    if args.dry_run:
        print("PERSISTENCE: SKIPPED (DRY RUN)")
    else:
        output = publish_proposal(s3, artifact)

        print("RUN ID:", artifact["run_id"])
        print("OUTPUT:", output)
        print("PERSISTENCE: SUCCESS")

    print("PROPOSE MAPPING: SUCCESS")


if __name__ == "__main__":
    main()
