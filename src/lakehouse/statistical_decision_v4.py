"""Run-scoped statistical review decisions."""

import re
import uuid

from datetime import datetime, timezone


def require(condition, message):
    if not condition:
        raise ValueError(message)


def build_decision(
    finding,
    previous,
    expected_version,
    decision,
    reviewer,
    reason,
    *,
    dq_manifest_sha256,
):

    require(
        decision in ("verified_valid", "revoked"),
        "Unsupported statistical decision",
    )

    require(
        finding["engine"] in ("IQR", "ISOLATION_FOREST"),
        "Finding is not reviewable",
    )

    expected_context = {
        "IQR": "IQR_BRONZE_MATCHED",
        "ISOLATION_FOREST": "IF_FEATURE_SCORE_MATCHED",
    }[finding["engine"]]

    require(
        finding["context_status"] == expected_context,
        "Finding context requires further review",
    )

    require(
        re.fullmatch(
            r"[a-f0-9]{64}",
            finding.get("evidence_sha256") or "",
        ),
        "Evidence fingerprint missing",
    )

    require(
        bool(re.fullmatch(
            r"[a-f0-9]{64}",
            dq_manifest_sha256,
        )),
        "Invalid DQ publication fingerprint",
    )

    require(
        bool(reviewer.strip())
        and len(reason.strip()) >= 8,
        "Reviewer and review reason required",
    )

    version = previous["version"] if previous else 0

    require(
        version == expected_version,
        "Stale decision version",
    )

    if previous:

        for key in (
            "issue_id",
            "rule_id",
            "person_id",
            "record_id",
            "event_timestamp",
            "evidence_sha256",
            "source_evidence_sha256",
        ):

            require(
                previous.get(key) == finding.get(key),
                "Finding evidence or identity changed",
            )

        require(
            previous["dq_manifest_sha256"]
            == dq_manifest_sha256,
            "DQ publication changed",
        )

    active = (
        previous is not None
        and previous["decision"] == "verified_valid"
    )

    require(
        not active if decision == "verified_valid" else active,
        "Invalid statistical review transition",
    )

    return {
        "event_id": uuid.uuid4().hex,
        "issue_id": finding["issue_id"],
        "rule_id": finding["rule_id"],
        "person_id": finding["person_id"],
        "record_id": finding.get("record_id"),
        "event_timestamp": finding.get("event_timestamp"),
        "evidence_sha256": finding["evidence_sha256"],
        "source_evidence_sha256":
            finding.get("source_evidence_sha256"),

        "dq_manifest_sha256": dq_manifest_sha256,

        "version": version + 1,
        "decision": decision,

        "reviewer": reviewer.strip(),
        "reason": reason.strip(),
        "decided_at": datetime.now(
            timezone.utc
        ).isoformat(),
    }
