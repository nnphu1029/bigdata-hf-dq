"""Verify execution plans against authoritative approved mappings."""

import hmac

from lakehouse.compile_mapping_plan_v3 import compile_batch
from lakehouse.mapping_storage import (
    encode_json,
    validate_source,
    validate_id,
)
from lakehouse.hashing import canonical_sha256


def verify_execution_plan(
    s3,
    plan,
    *,
    source,
    batch_id,
    approval_id,
    allow_partial=False,
):
    """Return a freshly verified plan, never the caller's plan."""

    validate_source(source)
    validate_id(batch_id, "batch ID")
    validate_id(approval_id, "approval ID")

    if not isinstance(plan, dict):
        raise ValueError("Invalid execution plan")

    encode_json(plan)

    if plan.get("format_version") != 4:
        raise ValueError("Unsupported plan version")

    if plan.get("execution_mode") != "STAGING_ONLY":
        raise ValueError("Only staging execution is permitted")

    for field, expected in (
        ("source", source),
        ("batch_id", batch_id),
        ("approval_id", approval_id),
    ):
        if plan.get(field) != expected:
            raise ValueError(f"Execution identity mismatch: {field}")

    payload = dict(plan)
    digest = payload.pop("plan_sha256", None)

    if not isinstance(digest, str):
        raise ValueError("Missing plan SHA256")

    if not hmac.compare_digest(
        digest,
        canonical_sha256(payload),
    ):
        raise ValueError("Execution plan SHA256 mismatch")

    # A valid checksum alone does not establish authenticity.
    # Recompile from the authoritative approval and Bronze.
    authoritative = compile_batch(
        s3,
        source,
        batch_id,
        approval_id,
    )

    if encode_json(plan) != encode_json(authoritative):
        raise ValueError("Execution plan differs from approved plan")

    allowed = {"READY"}

    if allow_partial is True:
        allowed.add("PARTIAL_READY")

    if authoritative["status"] not in allowed:
        raise ValueError(
            "Execution not permitted: "
            + authoritative["status"]
        )

    return authoritative
