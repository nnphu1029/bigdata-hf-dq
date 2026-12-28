"""Approve Gold release against current verified state."""

import hashlib

from lakehouse.gold_release_contract_v4 import (
    build_release_plan,
)
from lakehouse.gold_lifecycle_v4 import (
    resolve_current_gold_input,
)
from lakehouse.gold_release_ledger_v4 import (
    init_ledger,
    register_plan,
)
from lakehouse.gold_review_snapshot_v4 import (
    iter_latest_events,
)
from lakehouse.run_gold_gate_v4 import (
    pending_edits,
    verify_shards,
)
from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)
from lakehouse.validation_contract_v4 import (
    canonical_bytes,
    digest,
)
from lakehouse.statistical_ledger_v4 import lock


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_live_plan(conn, s3, plan):

    lock(conn)

    a = read_json(
        s3,
        plan["assessment_key"],
        plan["assessment_sha256"],
    )

    require(
        a == plan["assessment"],
        "Assessment changed",
    )

    current = resolve_current_gold_input(
        conn, s3,
        a["source"],
        a["batch_id"],
        allow_partial=a["allow_partial"],
    )

    contract = current["contract"]

    require(
        current["correction_run_id"]
            == a["correction_run_id"]
        and current["review_status"] == "OPEN"
        and digest(contract) == a["contract_sha256"],
        "Current Gold input changed",
    )

    require(
        pending_edits(conn, current) == 0,
        "Unresolved executable proposals",
    )

    snapshot = read_json(
        s3,
        a["review_snapshot_key"],
        a["review_snapshot_sha256"],
    )

    require(
        snapshot["status"] == "SNAPSHOT_READY"
        and snapshot["dq_run_id"] == contract["dq_run_id"]
        and snapshot["dq_manifest_sha256"]
            == contract["dq_manifest_sha256"]
        and snapshot["decisions_sha256"]
            == a["review_sha256"],
        "Review snapshot identity mismatch",
    )

    verify_shards(s3, snapshot)

    sha = hashlib.sha256()
    count = 0

    for event in iter_latest_events(
        conn, contract["dq_run_id"]
    ):
        sha.update(canonical_bytes(event) + b"\n")
        count += 1

    require(
        sha.hexdigest() == snapshot["decisions_sha256"]
        and count == snapshot["decision_count"],
        "Statistical review changed",
    )

    return {
        "contract": contract,
        "review_snapshot": snapshot,
        "threshold": a["threshold"],
        "release_plan": plan,
    }


def approve_release(
    engine, s3, assessment_key, **request
):

    assessment = read_json(
        s3,
        assessment_key,
        request["assessment_sha256"],
    )

    plan = build_release_plan(
        assessment,
        **request,
    )

    require(
        plan["assessment_key"] == assessment_key,
        "Assessment path mismatch",
    )

    init_ledger(engine)

    with engine.begin() as conn:

        verify_live_plan(conn, s3, plan)

        key = (
            "gold_release_plans_v4/"
            f"source={assessment['source']}/"
            f"batch_id={assessment['batch_id']}/"
            f"release_id={plan['release_id']}/"
            "plan.json"
        )

        write_once(s3, key, plan)

        return register_plan(conn, plan, key)
