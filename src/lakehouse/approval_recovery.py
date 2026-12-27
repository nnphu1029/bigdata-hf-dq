"""Conditional storage and recovery for approval publication."""

import hashlib
import json
import time
import random

from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    EndpointConnectionError,
    ConnectTimeoutError,
    ReadTimeoutError,
)

TRANSIENT_NETWORK_ERRORS = (
    ConnectionClosedError,
    EndpointConnectionError,
    ConnectTimeoutError,
    ReadTimeoutError,
)

from lakehouse import mapping_storage

from lakehouse.approval_contract import ApprovalReceipt

from lakehouse.approval_identity import (
    ApprovalRequestIdentity,
    request_key,
)


class ApprovalConflictError(RuntimeError):
    pass


def is_precondition_failure(exc: ClientError):

    response = exc.response

    return (
        response.get("ResponseMetadata", {}).get(
            "HTTPStatusCode"
        ) == 412
        or response.get("Error", {}).get("Code")
        in {"412", "PreconditionFailed"}
    )



def conditional_write(
    s3,
    key,
    value,
    *,
    max_bytes,
):
    """Retry transient conditional-write conflicts."""

    for attempt in range(4):

        try:
            return mapping_storage._write_immutable_json(
                s3,
                key,
                value,
                max_bytes=max_bytes,
            )

        except TRANSIENT_NETWORK_ERRORS:

            if attempt == 3:
                raise

            time.sleep(
                0.05 * (2 ** attempt)
                + random.uniform(0, 0.05)
            )

        except ClientError as exc:

            response = exc.response

            status = response.get(
                "ResponseMetadata", {}
            ).get("HTTPStatusCode")

            code = response.get(
                "Error", {}
            ).get("Code")

            conflict = (
                status == 409
                or code == "ConditionalRequestConflict"
            )

            if not conflict or attempt == 3:
                raise

            time.sleep(
                0.05 * (2 ** attempt)
                + random.uniform(0, 0.05)
            )


def read_existing(
    s3,
    key,
    *,
    max_bytes=16 * 1024 * 1024,
    include_last_modified=False,
):
    """Read one bounded object and construct its receipt."""

    if not key.startswith("mapping_approvals/"):
        raise ValueError("Invalid approval prefix")

    response = s3.get_object(
        Bucket="silver",
        Key=key,
    )

    body = response["Body"]

    try:
        size = response["ContentLength"]

        if type(size) is not int or not (
            0 < size <= max_bytes
        ):
            raise ValueError("Invalid artifact size")

        payload = body.read(size + 1)

    finally:
        body.close()

    if len(payload) != size:
        raise RuntimeError("Artifact size mismatch")

    digest = hashlib.sha256(payload).hexdigest()

    if response.get("Metadata", {}).get("sha256") != digest:
        raise RuntimeError("Stored SHA256 mismatch")

    value = json.loads(payload)

    if not isinstance(value, dict):
        raise ValueError("Invalid approval object")

    if mapping_storage.encode_json(value) != payload:
        raise RuntimeError("Non-canonical approval object")

    receipt = ApprovalReceipt(
        bucket="silver",
        key=key,
        etag=response["ETag"],
        version_id=response.get("VersionId"),
        sha256=digest,
        size_bytes=size,
    )

    if include_last_modified:
        from datetime import timezone

        modified = response.get("LastModified")

        if modified is None or modified.utcoffset() is None:
            raise RuntimeError(
                "Missing storage modification timestamp"
            )

        return (
            value,
            receipt,
            modified.astimezone(timezone.utc).isoformat(),
        )

    return value, receipt


def write_or_reuse(
    s3,
    key,
    value,
    *,
    max_bytes=16 * 1024 * 1024,
):
    """Create an immutable object or reuse identical content."""

    if not key.startswith("mapping_approvals/"):
        raise ValueError("Invalid approval prefix")

    expected = mapping_storage.encode_json(value)

    if len(expected) > max_bytes:
        raise ValueError("Artifact exceeds size limit")

    try:

        receipt = conditional_write(
            s3,
            key,
            value,
            max_bytes=max_bytes,
        )

        return ApprovalReceipt.model_validate(receipt)

    except ClientError as exc:

        if not is_precondition_failure(exc):
            raise

    existing, receipt = read_existing(
        s3,
        key,
        max_bytes=max_bytes,
    )

    if mapping_storage.encode_json(existing) != expected:
        raise ApprovalConflictError(
            "Existing approval object differs"
        )

    return receipt


def claim_request(
    s3,
    identity: ApprovalRequestIdentity,
) -> ApprovalRequestIdentity:
    """Persist or recover the original request identity."""

    identity = ApprovalRequestIdentity.model_validate(
        identity.model_dump(mode="python")
    )

    key = request_key(identity)

    try:

        conditional_write(
            s3,
            key,
            identity.model_dump(mode="json"),
            max_bytes=64 * 1024,
        )

        return identity

    except ClientError as exc:

        if not is_precondition_failure(exc):
            raise

    existing, _ = read_existing(
        s3,
        key,
        max_bytes=64 * 1024,
    )

    stored = ApprovalRequestIdentity.model_validate(
        existing
    )

    expected = identity.model_dump(mode="json")
    actual = stored.model_dump(mode="json")

    # Retries must preserve the first accepted timestamp.
    expected["audit"].pop("reviewed_at")
    actual["audit"].pop("reviewed_at")

    if expected != actual:
        raise ApprovalConflictError(
            "Idempotency key bound to another request"
        )

    return stored
