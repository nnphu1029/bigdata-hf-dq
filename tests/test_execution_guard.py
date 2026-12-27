from copy import deepcopy
from unittest.mock import patch

import pytest

from lakehouse.execution_guard import verify_execution_plan
from lakehouse.hashing import canonical_sha256


IDENTITY = {
    "source": "test_hospital",
    "batch_id": "a" * 32,
    "approval_id": "b" * 32,
}


def seal(plan):
    plan.pop("plan_sha256", None)
    plan["plan_sha256"] = canonical_sha256(plan)
    return plan


def fixture(status="READY"):
    return seal({
        **IDENTITY,
        "format_version": 4,
        "execution_mode": "STAGING_ONLY",
        "status": status,
        "tables": [] if status == "BLOCKED" else ["person"],
        "datasets": [],
    })


def verify(plan, authoritative, **kwargs):
    with patch(
        "lakehouse.execution_guard.compile_batch",
        return_value=authoritative,
    ):
        return verify_execution_plan(
            None,
            plan,
            **IDENTITY,
            **kwargs,
        )


def test_valid_plan():
    plan = fixture()
    trusted = deepcopy(plan)

    assert verify(plan, trusted) is trusted


def test_modified_plan():
    trusted = fixture()
    plan = deepcopy(trusted)
    plan["tables"].append("measurement")

    with pytest.raises(ValueError, match="SHA256"):
        verify(plan, trusted)


def test_modified_and_rehashed_plan():
    trusted = fixture()
    plan = deepcopy(trusted)
    plan["tables"].append("measurement")
    seal(plan)

    with pytest.raises(ValueError, match="approved plan"):
        verify(plan, trusted)


def test_wrong_approval():
    trusted = fixture()
    plan = deepcopy(trusted)
    plan["approval_id"] = "c" * 32
    seal(plan)

    with pytest.raises(ValueError, match="identity mismatch"):
        verify(plan, trusted)


def test_wrong_version():
    plan = fixture()
    plan["format_version"] = 3
    seal(plan)

    with pytest.raises(ValueError, match="version"):
        verify(plan, plan)


def test_wrong_execution_mode():
    plan = fixture()
    plan["execution_mode"] = "PUBLISH"
    seal(plan)

    with pytest.raises(ValueError, match="staging"):
        verify(plan, plan)


def test_blocked_never_executable():
    plan = fixture("BLOCKED")

    with pytest.raises(ValueError, match="BLOCKED"):
        verify(plan, plan, allow_partial=True)


def test_partial_requires_explicit_permission():
    plan = fixture("PARTIAL_READY")

    with pytest.raises(ValueError, match="PARTIAL_READY"):
        verify(plan, plan)


def test_partial_with_permission():
    plan = fixture("PARTIAL_READY")

    assert verify(plan, plan, allow_partial=True) == plan


def test_authoritative_verification_failure():
    plan = fixture()

    with patch(
        "lakehouse.execution_guard.compile_batch",
        side_effect=RuntimeError("Bronze identity changed"),
    ):
        with pytest.raises(RuntimeError, match="Bronze"):
            verify_execution_plan(None, plan, **IDENTITY)
