"""Validated manual correction proposals; never mutates CDM."""

import hashlib
import json
import math
import re
import uuid

from dataclasses import asdict

from agent.correction.models import (
    FixOp,
    validate_proposal_ops,
)

from lakehouse.manual_policy_v4 import (
    UNIT,
    MISSING,
    RANGE,
    IQR,
)


def require(condition, message):

    if not condition:
        raise ValueError(message)


def sha256_json(value):

    raw = json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )

    return hashlib.sha256(
        raw.encode("utf-8")
    ).hexdigest()


def parse_number(value):

    raw = str(value).strip()

    require(
        len(raw) <= 32
        and re.fullmatch(
            r"[+-]?[0-9]+(?:[.,][0-9]+)?",
            raw,
        ),
        "Invalid decimal value",
    )

    raw = raw.replace(",", ".")

    number = float(raw)

    require(
        math.isfinite(number),
        "Non-finite value rejected",
    )

    return raw, number


def old_text(value):

    return None if value is None else str(value)


def validate_identity(reviewer, reason, source_ref):

    require(
        isinstance(reviewer, str)
        and bool(reviewer.strip()),
        "Reviewer required",
    )

    require(
        isinstance(reason, str)
        and len(reason.strip()) >= 8,
        "Review reason required",
    )

    require(
        isinstance(source_ref, str)
        and len(source_ref.strip()) >= 3,
        "Source document reference required",
    )


def build_manual_proposal(
    context,
    value,
    reviewer,
    reason,
    source_ref,
    *,
    confirm_existing_unit=False,
):

    validate_identity(
        reviewer, reason, source_ref
    )

    candidate = context["candidate"]
    row = context["before_row"]

    require(
        candidate["status"] == "PENDING_HUMAN_REVIEW"
        and candidate["bronze_status"] == "BRONZE_MATCHED",
        "Candidate does not have verified source identity",
    )

    require(
        re.fullmatch(
            r"[a-f0-9]{64}",
            candidate.get("evidence_sha256") or "",
        ),
        "Source evidence fingerprint missing",
    )

    mid = int(candidate["record_id"])

    require(
        mid > 0
        and int(row["measurement_id"]) == mid
        and int(row["person_id"])
        == int(candidate["person_id"]),
        "Measurement identity mismatch",
    )

    require(
        context["source_evidence_sha256"]
        == candidate["evidence_sha256"],
        "Source evidence changed",
    )

    kind = candidate["kind"]

    label = row["measurement_source_value"]
    current_unit = row["unit_source_value"]
    current_value = row["value_as_number"]

    units = {}

    for item in context["unit_options"]:

        require(
            item["label"] == label,
            "Unit option measurement mismatch",
        )

        unit = item["source_unit"]

        require(
            unit not in units,
            "Ambiguous unit configuration",
        )

        units[unit] = item

    ops = []

    if kind == UNIT:

        new_unit = str(value).strip()

        require(
            new_unit in units
            and new_unit != current_unit,
            "Invalid or unchanged unit",
        )

        if current_value is not None:
            require(
                confirm_existing_unit,
                "Confirm existing value uses the new unit",
            )

        target_concept = int(
            units[new_unit]["unit_concept_id"]
        )

        require(
            target_concept > 0,
            "Target unit concept is not verified",
        )

        ops.append(
            FixOp(
                "update",
                "measurement",
                mid,
                "unit_source_value",
                old_text(current_unit),
                new_unit,
            )
        )

        old_concept = row["unit_concept_id"]

        if old_concept != target_concept:

            ops.append(
                FixOp(
                    "update",
                    "measurement",
                    mid,
                    "unit_concept_id",
                    old_text(old_concept),
                    str(target_concept),
                )
            )

    elif kind in (MISSING, RANGE, IQR):

        require(
            current_unit in units,
            "Resolve unknown unit before numeric correction",
        )

        expected_concept = int(
            units[current_unit]["unit_concept_id"]
        )

        if expected_concept > 0:

            require(
                row["unit_concept_id"]
                == expected_concept,
                "Existing unit concept mismatch",
            )

        if kind == MISSING:

            require(
                current_value is None,
                "Missing result is no longer missing",
            )

        raw, number = parse_number(value)

        require(
            current_value is None
            or float(current_value) != number,
            "No-op correction rejected",
        )

        if label == "LVEF" and current_unit == "%":

            require(
                0 <= number <= 100,
                "LVEF percentage outside schema policy",
            )

        if kind == RANGE:

            low = row.get("range_low")
            high = row.get("range_high")

            require(
                low is None or number >= float(low),
                "Value remains below recorded range",
            )

            require(
                high is None or number <= float(high),
                "Value remains above recorded range",
            )

        ops.append(
            FixOp(
                "update",
                "measurement",
                mid,
                "value_as_number",
                old_text(current_value),
                raw,
            )
        )

    else:

        raise ValueError("Unsupported manual correction kind")

    validate_proposal_ops(ops)

    serialized = [
        asdict(op)
        for op in ops
    ]

    return {
        "manual_proposal_id": uuid.uuid4().hex,

        "group_id": candidate["group_id"],
        "issue_id": candidate["issue_id"],
        "rule_id": candidate["rule_id"],
        "table": "measurement",

        "source": "manual",
        "confirm_existing_unit": bool(
            confirm_existing_unit
        ),
        "fix_type": "MANUAL_CORRECTION",
        "risk": "high",
        "status": "PENDING_REVIEW",

        "reviewer": reviewer.strip(),
        "reason": reason.strip(),
        "source_ref": source_ref.strip(),

        "selection_manifest_sha256":
            context["selection_manifest_sha256"],

        "delta_version": context["delta_version"],

        "evidence_sha256": candidate["evidence_sha256"],

        "before_row_sha256": sha256_json(row),

        "ops": serialized,

        "operation_count": len(serialized),

        "fingerprint": hashlib.sha256(
            json.dumps(
                serialized,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:16],
    }
