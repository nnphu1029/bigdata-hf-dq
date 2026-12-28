"""Manual correction candidate policy inherited from master."""

from agent.correction.models import FixOp


UNIT = "MEASUREMENT_UNIT_UNMAPPED"
MISSING = "MEASUREMENT_RESULT_MISSING"
RANGE = "MEASUREMENT_OUTSIDE_RECORDED_RANGE"
IQR = "IQR"

PRIORITY = {
    UNIT: 0,
    MISSING: 1,
    RANGE: 2,
    IQR: 3,
}


def reserved_measurements(proposals):
    """Reserve both delete targets and duplicate keepers."""

    reserved = set()

    for proposal in proposals:

        for raw in proposal["ops"]:

            op = FixOp.from_dict(raw)

            if op.table != "measurement":
                continue

            reserved.add(op.record_id)

            if op.kind == "delete":
                reserved.add(int(op.new))

    return reserved


def candidate_kind(finding):

    if finding["table_name"].upper() != "MEASUREMENT":
        return None

    if finding["scope"].upper() != "RECORD":
        return None

    rule = finding["rule_id"]

    if rule in (UNIT, MISSING, RANGE):
        return rule

    if (
        finding["engine"] == "IQR"
        and finding["issue_type"] == "UNIVARIATE_OUTLIER"
        and finding["severity"].upper() == "REVIEW"
    ):
        return IQR

    return None


def select_candidates(findings, snapshots, reserved):
    """Select one candidate per measurement.

    snapshots: mapping measurement_id -> complete Silver row.

    This function does not authorize or apply edits.
    """

    ranked = {}

    for finding in findings:

        kind = candidate_kind(finding)

        if kind is None:
            continue

        mid = int(finding["record_id"])

        if mid <= 0:
            raise RuntimeError("Invalid measurement ID")

        if mid in reserved:
            continue

        row = snapshots.get(mid)

        if row is None:
            raise RuntimeError("Missing measurement snapshot")

        if int(row["measurement_id"]) != mid:
            raise RuntimeError("Snapshot identity mismatch")

        if int(row["person_id"]) != int(finding["person_id"]):
            raise RuntimeError("Patient identity mismatch")

        if (
            kind == MISSING
            and row["value_as_number"] is not None
        ):
            continue

        score = (
            PRIORITY[kind],
            str(finding["issue_id"]),
        )

        previous = ranked.get(mid)

        if previous is not None and score >= previous[0]:
            continue

        ranked[mid] = (
            score,
            {
                "issue_id": finding["issue_id"],
                "group_id": finding["group_id"],
                "rule_id": finding["rule_id"],
                "record_id": mid,
                "person_id": int(row["person_id"]),
                "kind": kind,
                "status": "PENDING_SOURCE_REVIEW",
            },
        )

    return [
        ranked[mid][1]
        for mid in sorted(ranked)
    ]
