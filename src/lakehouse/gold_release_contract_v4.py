"""Immutable Gold release approval contract."""

import re

from lakehouse.validation_contract_v4 import digest


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build_release_plan(
    assessment,
    *,
    assessment_sha256,
    release_id,
    reviewer,
    reason,
    confirmed,
    expected_count,
    expected_threshold,
    accept_partial=False,
):

    require(
        digest(assessment) == assessment_sha256,
        "Assessment changed",
    )

    require(
        assessment["status"] == "ASSESSED"
        and assessment["passed"] is True
        and assessment["release_ready"] is True
        and assessment["release_blockers"] == []
        and assessment["review_status"] == "OPEN"
        and assessment["pending_edits"] == 0
        and assessment["cdm_mutations"] == 0,
        "Gold assessment is not release-ready",
    )

    total = assessment["total_people"]
    eligible = assessment["eligible_people"]
    threshold = assessment["threshold"]

    require(
        all(type(x) is int for x in (
            total, eligible, threshold, expected_count,
            expected_threshold, assessment["excluded_people"],
        ))
        and 0 < eligible <= total
        and assessment["excluded_people"] == total - eligible
        and 1 <= threshold <= 100
        and eligible * 100 >= threshold * total
        and assessment["population_errors"] == 0,
        "Invalid Gold quality gate",
    )

    require(
        eligible == expected_count
        and threshold == expected_threshold,
        "Reviewed Gold counts or threshold changed",
    )

    require(
        type(assessment["partial"]) is bool
        and type(assessment["allow_partial"]) is bool
        and type(accept_partial) is bool,
        "Invalid partial policy",
    )

    require(
        not assessment["partial"]
        or (
            assessment["allow_partial"]
            and accept_partial
        ),
        "Partial Silver requires explicit approval",
    )

    require(
        confirmed is True
        and isinstance(reviewer, str)
        and 0 < len(reviewer.strip()) <= 128
        and isinstance(reason, str)
        and 8 <= len(reason.strip()) <= 2000,
        "Release confirmation required",
    )

    require(
        bool(re.fullmatch(
            r"[A-Za-z0-9_-]{1,128}",
            assessment["source"],
        )),
        "Invalid source",
    )

    for value in (
        release_id,
        assessment["batch_id"],
        assessment["approval_id"],
        assessment["attempt_id"],
        assessment["correction_run_id"],
        assessment["dq_run_id"],
        assessment["assessment_id"],
    ):
        require(
            bool(re.fullmatch(r"[a-f0-9]{32}", value)),
            "Invalid release identity",
        )

    for field in (
        "dq_manifest_sha256",
        "silver_publication_sha256",
        "contract_sha256",
        "review_snapshot_sha256",
        "review_sha256",
    ):
        require(
            bool(re.fullmatch(
                r"[a-f0-9]{64}", assessment[field]
            )),
            f"Invalid fingerprint: {field}",
        )

    assessment_prefix = (
        "gold_preparation_v4/"
        f"batch_id={assessment['batch_id']}/"
        f"assessment_id={assessment['assessment_id']}"
    )

    require(
        assessment["review_snapshot_key"]
        == assessment_prefix + "/review/manifest.json",
        "Invalid review snapshot path",
    )

    return {
        "schema_version": 1,
        "status": "APPROVED",
        "release_id": release_id,
        "assessment_sha256": assessment_sha256,
        "assessment_key":
            assessment_prefix + "/assessment.json",
        "assessment": assessment,
        "reviewer": reviewer.strip(),
        "reason": reason.strip(),
        "accept_partial": accept_partial,
        "output_prefix": (
            "gold_v4/"
            f"source={assessment['source']}/"
            f"batch_id={assessment['batch_id']}/"
            f"release_id={release_id}"
        ),
    }
