"""Immutable storage for multi-dataset mapping proposals."""

import hashlib
import json
import re

from lakehouse.artifact_privacy import (
    prepare_storage_artifact,
)

from lakehouse.hashing import canonical_sha256


BUCKET = "silver"
PREFIX = "mapping_proposals"

MAX_ARTIFACT_BYTES = 16 * 1024 * 1024


def validate_source(source):

    if not isinstance(source, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]+", source
    ):
        raise ValueError("Invalid source")


def validate_id(value, name):

    if not isinstance(value, str) or not re.fullmatch(
        r"[a-f0-9]{32}", value
    ):
        raise ValueError(f"Invalid {name}")


def validate_dataset_id(dataset_id):

    if not isinstance(dataset_id, str) or not re.fullmatch(
        r"file-[0-9]{4,}(?:-sheet-[0-9]{4,})?",
        dataset_id,
    ):
        raise ValueError("Invalid dataset ID")


def proposal_prefix(source, batch_id, proposal_id):

    validate_source(source)
    validate_id(batch_id, "batch ID")
    validate_id(proposal_id, "proposal ID")

    return (
        f"{PREFIX}/source={source}/"
        f"batch_id={batch_id}/"
        f"proposal_id={proposal_id}/"
    )


def artifact_key(
    source,
    batch_id,
    proposal_id,
    dataset_id,
):

    validate_dataset_id(dataset_id)

    return (
        proposal_prefix(
            source,
            batch_id,
            proposal_id,
        )
        + f"datasets/{dataset_id}.json"
    )


def encode_json(value):

    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")

    if len(payload) > MAX_ARTIFACT_BYTES:
        raise ValueError("Artifact exceeds size limit")

    return payload


def read_verified_json(s3, receipt):

    if receipt["bucket"] != BUCKET:
        raise ValueError("Invalid storage bucket")

    expected_size = receipt["size_bytes"]

    if type(expected_size) is not int or not (
        0 < expected_size <= MAX_ARTIFACT_BYTES
    ):
        raise ValueError("Invalid artifact size")

    args = {
        "Bucket": BUCKET,
        "Key": receipt["key"],
        "IfMatch": receipt["etag"],
    }

    if receipt.get("version_id") is not None:
        args["VersionId"] = receipt["version_id"]

    response = s3.get_object(**args)
    body = response["Body"]

    try:
        if response["ContentLength"] != expected_size:
            raise RuntimeError("Artifact size mismatch")

        if response.get("ETag") != receipt["etag"]:
            raise RuntimeError("Artifact ETag mismatch")

        expected_version = receipt.get("version_id")

        if (
            expected_version is not None
            and response.get("VersionId") != expected_version
        ):
            raise RuntimeError("Artifact version mismatch")

        payload = body.read(expected_size + 1)

    finally:
        body.close()

    if len(payload) != expected_size:
        raise RuntimeError("Artifact size mismatch")

    actual_hash = hashlib.sha256(payload).hexdigest()

    if actual_hash != receipt["sha256"]:
        raise RuntimeError("Artifact SHA256 mismatch")

    return json.loads(payload)


def write_immutable_json(s3, key, value):
    """Write an immutable mapping proposal object."""

    if not key.startswith(PREFIX + "/"):
        raise ValueError("Invalid storage prefix")

    return _write_immutable_json(
        s3,
        key,
        value,
    )


def _write_immutable_json(
    s3,
    key,
    value,
    *,
    max_bytes=MAX_ARTIFACT_BYTES,
):
    """Internal shared writer for validated storage keys."""

    if not key.startswith((
        PREFIX + "/",
        "mapping_approvals/",
    )):
        raise ValueError("Invalid storage prefix")

    if type(max_bytes) is not int or not (
        0 < max_bytes <= MAX_ARTIFACT_BYTES
    ):
        raise ValueError("Invalid artifact size limit")

    payload = encode_json(value)

    if len(payload) > max_bytes:
        raise ValueError("Artifact exceeds size limit")

    digest = hashlib.sha256(payload).hexdigest()

    response = s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=payload,
        ContentType="application/json",
        Metadata={"sha256": digest},
        IfNoneMatch="*",
    )

    receipt = {
        "bucket": BUCKET,
        "key": key,
        "etag": response["ETag"],
        "version_id": response.get("VersionId"),
        "sha256": digest,
        "size_bytes": len(payload),
    }

    # Size, ETag, version and SHA256 are verified
    # against the original serialized payload.
    read_verified_json(s3, receipt)

    return receipt


def store_mapping_artifact(s3, artifact):

    identity = artifact["source"]

    source = identity["source"]
    batch_id = artifact["batch_id"]
    proposal_id = artifact["batch_proposal_id"]
    dataset_id = identity["dataset_id"]

    validate_id(artifact["run_id"], "run ID")

    if identity["bucket"] != "bronze":
        raise ValueError("Invalid Bronze source bucket")

    key = artifact_key(
        source,
        batch_id,
        proposal_id,
        dataset_id,
    )

    stored = prepare_storage_artifact(artifact)

    receipt = write_immutable_json(
        s3,
        key,
        stored,
    )

    receipt.update({
        "source": source,
        "batch_id": batch_id,
        "batch_proposal_id": proposal_id,
        "dataset_id": dataset_id,
        "run_id": stored["run_id"],
        "mapping_sha256": stored["mapping_sha256"],
        "original_mapping_sha256": (
            stored["original_mapping_sha256"]
        ),
    })

    return receipt


def read_mapping_artifact(s3, receipt):
    """Verify a stored artifact against its receipt."""

    expected_key = artifact_key(
        receipt["source"],
        receipt["batch_id"],
        receipt["batch_proposal_id"],
        receipt["dataset_id"],
    )

    if receipt["key"] != expected_key:
        raise RuntimeError("Artifact key mismatch")

    artifact = read_verified_json(s3, receipt)

    checks = (
        artifact["batch_id"] == receipt["batch_id"],
        artifact["run_id"] == receipt["run_id"],
        artifact["batch_proposal_id"]
            == receipt["batch_proposal_id"],
        artifact["source"]["source"]
            == receipt["source"],
        artifact["source"]["dataset_id"]
            == receipt["dataset_id"],
        artifact["status"] == "PENDING_REVIEW",
        artifact["mapping_sha256"]
            == receipt["mapping_sha256"],
        artifact["original_mapping_sha256"]
            == receipt["original_mapping_sha256"],
        canonical_sha256(artifact["mapping_spec"])
            == artifact["mapping_sha256"],
        artifact["privacy"]["profile_minimized"] is True,
    )

    if not all(checks):
        raise RuntimeError("Artifact identity mismatch")

    return artifact
