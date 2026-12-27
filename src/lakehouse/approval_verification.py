"""Verify approved mappings against published proposals and Bronze."""

from agent.harmonizer.models import MappingSpec

from lakehouse import (
    bronze_reader,
    mapping_storage,
    mapping_publication,
)

from lakehouse.hashing import canonical_sha256

from lakehouse.approval_contract import (
    BronzeIdentity,
    DatasetApproval,
)

from lakehouse.approval_validator import (
    require_proposal_consistency,
)


def require_equal(actual, expected, label):
    """Fail closed when immutable metadata differs."""

    if actual != expected:
        raise ValueError(f"{label} mismatch")


def index_by_dataset(items):
    """Build a unique dataset lookup."""

    result = {}

    for item in items:

        dataset_id = item["dataset_id"]

        if dataset_id in result:
            raise ValueError("Duplicate dataset identity")

        result[dataset_id] = item

    return result


def bronze_identity(dataset):
    """Convert manifest metadata to the approval contract."""

    return BronzeIdentity(
        bucket="bronze",
        key=dataset["key"],
        etag=dataset["etag"],
        version_id=dataset.get("version_id"),
        sha256=dataset["sha256"],
        total_rows=dataset["records"],
        columns=dataset["columns"],
    )


def _verify_loaded_dataset_approval(
    s3,
    approval,
    proposal_entry,
    dataset,
    manifest_hash,
    artifact,
):
    """Verify an artifact already loaded by trusted backend code."""

    receipt = proposal_entry["artifact"]

    expected_receipt = {
        "source": approval.source,
        "batch_id": approval.batch_id,
        "batch_proposal_id": approval.batch_proposal_id,
        "dataset_id": approval.dataset_id,
        "run_id": approval.proposal_run_id,
        "mapping_sha256": approval.proposal_mapping_sha256,
        "original_mapping_sha256":
            approval.original_mapping_sha256,
    }

    for key, expected in expected_receipt.items():

        require_equal(
            receipt[key],
            expected,
            f"Proposal receipt {key}",
        )

    expected_entry = {
        "dataset_id": approval.dataset_id,
        "run_id": approval.proposal_run_id,
        "mapping_sha256": approval.proposal_mapping_sha256,
        "original_mapping_sha256":
            approval.original_mapping_sha256,
    }

    for key, expected in expected_entry.items():

        require_equal(
            proposal_entry[key],
            expected,
            f"Proposal entry {key}",
        )

    expected_bronze = bronze_identity(dataset)

    require_equal(
        approval.bronze,
        expected_bronze,
        "Approved Bronze identity",
    )

    require_equal(
        canonical_sha256(artifact["mapping_spec"]),
        approval.proposal_mapping_sha256,
        "Loaded proposal mapping hash",
    )

    identity = artifact["source"]

    expected_identity = {
        **expected_bronze.model_dump(mode="json"),
        "source": approval.source,
        "dataset_id": approval.dataset_id,
        "manifest_sha256": manifest_hash,
    }

    for key, expected in expected_identity.items():

        require_equal(
            identity.get(key),
            expected,
            f"Proposal Bronze {key}",
        )

    original = MappingSpec.model_validate(
        artifact["mapping_spec"]
    )

    require_proposal_consistency(
        original,
        approval.mapping_spec,
        expected_bronze.columns,
    )

    bronze_reader.verify_dataset(
        s3,
        dataset,
    )


def verify_dataset_approval(
    s3,
    approval,
    proposal_entry,
    dataset,
    manifest_hash,
):
    """Independently read and verify a dataset approval."""

    artifact = mapping_storage.read_mapping_artifact(
        s3,
        proposal_entry["artifact"],
    )

    _verify_loaded_dataset_approval(
        s3,
        approval,
        proposal_entry,
        dataset,
        manifest_hash,
        artifact,
    )


def verify_batch_approvals(
    s3,
    approvals: list[DatasetApproval],
) -> dict:
    """Verify complete batch approvals without reading Bronze rows."""

    if not approvals:
        raise ValueError("Empty batch approval")

    # Revalidate to detect mutations after model construction.
    approvals = [
        DatasetApproval.model_validate(
            item.model_dump(mode="python")
        )
        for item in approvals
    ]

    first = approvals[0]

    identity_fields = (
        "source",
        "batch_id",
        "batch_proposal_id",
        "approval_id",
        "manifest_sha256",
    )

    approved_by_id = {}

    for approval in approvals:

        for field in identity_fields:

            require_equal(
                getattr(approval, field),
                getattr(first, field),
                f"Batch approval {field}",
            )

        if approval.dataset_id in approved_by_id:
            raise ValueError("Duplicate dataset approval")

        approved_by_id[approval.dataset_id] = approval

    index = mapping_publication.read_published_index(
        s3,
        first.source,
        first.batch_id,
        first.batch_proposal_id,
    )

    manifest = bronze_reader.load_batch(
        s3,
        first.source,
        first.batch_id,
    )

    manifest_hash = canonical_sha256(manifest)

    require_equal(
        manifest["source"],
        first.source,
        "Manifest source",
    )

    require_equal(
        manifest["batch_id"],
        first.batch_id,
        "Manifest batch ID",
    )

    require_equal(
        first.manifest_sha256,
        manifest_hash,
        "Approval manifest hash",
    )

    require_equal(
        index["manifest_sha256"],
        manifest_hash,
        "Proposal manifest hash",
    )

    require_equal(
        index["manifest_version"],
        manifest["schema_version"],
        "Manifest version",
    )

    datasets = index_by_dataset(
        bronze_reader.list_datasets(manifest)
    )

    proposals = index_by_dataset(
        index["datasets"]
    )

    require_equal(
        set(approved_by_id),
        set(datasets),
        "Approved dataset set",
    )

    require_equal(
        set(proposals),
        set(datasets),
        "Proposed dataset set",
    )

    require_equal(
        index["dataset_count"],
        len(datasets),
        "Proposal dataset count",
    )

    for dataset_id, dataset in datasets.items():

        verify_dataset_approval(
            s3,
            approved_by_id[dataset_id],
            proposals[dataset_id],
            dataset,
            manifest_hash,
        )

    # Recheck manifest before returning.
    current_manifest = bronze_reader.load_batch(
        s3,
        first.source,
        first.batch_id,
    )

    require_equal(
        canonical_sha256(current_manifest),
        manifest_hash,
        "Final Bronze manifest hash",
    )

    return {
        "source": first.source,
        "batch_id": first.batch_id,
        "batch_proposal_id": first.batch_proposal_id,
        "approval_id": first.approval_id,
        "manifest_sha256": manifest_hash,
        "dataset_count": len(datasets),
        "verified_datasets": len(datasets),
        "total_rows": manifest["total_records"],
        "status": "VERIFIED",
    }
