"""Build execution plans from approved immutable proposals."""

import uuid

from lakehouse.manual_review_v4 import read_manual_proposal

from sqlalchemy import text

from agent.correction.models import (
    FixOp,
    validate_proposal_ops,
)

from lakehouse.review_control_v4 import (
    RUN,
    PROPOSAL,
    DECISION,
)

from lakehouse.review_reader_v4 import (
    read_verified_proposals,
)

from lakehouse.validation_contract_v4 import digest


def require(condition, message):

    if not condition:
        raise RuntimeError(message)


def build_execution_plan(conn, s3, run_id):
    """Caller must hold shared review transaction lock."""

    run = conn.execute(text(f"""
        SELECT * FROM {RUN}
        WHERE correction_run_id = :run_id
        FOR UPDATE
    """), {
        "run_id": run_id,
    }).mappings().first()

    require(
        run is not None and run["status"] == "OPEN",
        "Correction run is not open",
    )

    approvals = conn.execute(text(f"""
        SELECT
            p.proposal_id,
            p.origin,
            p.payload_manifest_key,
            p.payload_manifest_sha256,
            p.ops_count,
            p.proposal_sha256,
            p.operations_sha256,
            d.proposal_sha256 AS approved_proposal_sha256,
            d.operations_sha256 AS approved_operations_sha256,
            d.reviewer,
            d.reason
        FROM {PROPOSAL} p
        JOIN {DECISION} d
        USING (correction_run_id, proposal_id)
        WHERE p.correction_run_id = :run_id
          AND d.decision = 'approved_pending_apply'
    """), {
        "run_id": run_id,
    }).mappings().all()

    require(
        len(approvals) == 1,
        "Exactly one approved proposal required",
    )

    approval = approvals[0]

    snapshot = read_verified_proposals(
        s3,
        run["manifest_key"],
        selected_proposal_id=(
            approval["proposal_id"]
            if approval["origin"] == "agent"
            else None
        ),
    )

    require(
        snapshot["manifest_sha256"]
        == run["manifest_sha256"]
        and snapshot["proposals_sha256"]
        == run["proposals_sha256"]
        and snapshot["dq_manifest_sha256"]
        == run["dq_manifest_sha256"]
        and snapshot["silver_publication_sha256"]
        == run["silver_publication_sha256"],
        "Approved input identity changed",
    )

    manual_context = None

    if approval["origin"] == "agent":

        proposal = snapshot["selected_proposal"]

        require(
            proposal is not None,
            "Approved proposal not found",
        )

        registered = snapshot["proposals"][
            approval["proposal_id"]
        ]

    else:

        proposal, registered, manual_context = (
            read_manual_proposal(
                s3,
                approval["payload_manifest_key"],
                snapshot,
            )
        )

        require(
            registered["payload_manifest_sha256"]
            == approval["payload_manifest_sha256"],
            "Manual manifest changed",
        )

    require(
        registered["proposal_sha256"]
        == approval["proposal_sha256"]
        == approval["approved_proposal_sha256"],
        "Approved proposal fingerprint mismatch",
    )

    require(
        registered["operations_sha256"]
        == approval["operations_sha256"]
        == approval["approved_operations_sha256"],
        "Approved operations fingerprint mismatch",
    )

    ops = [
        FixOp.from_dict(raw)
        for raw in proposal["ops"]
    ]

    validate_proposal_ops(ops)

    require(
        len(ops) == approval["ops_count"]
        and len(ops) > 0,
        "Invalid approved operation count",
    )

    tables = {op.table for op in ops}
    kinds = {op.kind for op in ops}

    require(
        len(tables) == 1 and len(kinds) == 1,
        "Mixed table or operation execution not supported",
    )

    table = next(iter(tables))
    operation = next(iter(kinds))

    contract = snapshot["contract"]

    artifact = contract["silver_artifacts"][table]

    require(
        proposal["delta_version"] == artifact["version"],
        "Approved Silver version mismatch",
    )

    execution_id = uuid.uuid4().hex

    prefix = run["manifest_key"].rsplit("/", 1)[0]

    require(
        prefix.startswith("correction_proposals_v4/"),
        "Invalid correction publication prefix",
    )

    suffix = prefix.split("/", 1)[1]

    return {
        "schema_version": 1,
        "status": "PLANNED",

        "execution_id": execution_id,
        "correction_run_id": run_id,
        "identity": snapshot["identity"],

        "execution_mode": "NEW_SNAPSHOT_REVISION",
        "base_mutations_allowed": False,

        "table": table,
        "operation": operation,
        "operation_count": len(ops),

        "proposal_id": approval["proposal_id"],
        "origin": approval["origin"],
        "manual_context": manual_context,
        "manual_before_row_sha256":
            proposal.get("before_row_sha256"),
        "manual_payload_manifest_key":
            approval["payload_manifest_key"],
        "manual_payload_manifest_sha256":
            approval["payload_manifest_sha256"],
        "group_id": proposal["group_id"],
        "rule_id": proposal["rule_id"],

        "proposal_manifest_key":
            run["manifest_key"],
        "proposal_manifest_sha256":
            run["manifest_sha256"],

        "proposal_sha256":
            approval["proposal_sha256"],
        "operations_sha256":
            approval["operations_sha256"],

        "correction_input_manifest_sha256":
            snapshot["input_manifest_sha256"],

        "dq_manifest_sha256":
            run["dq_manifest_sha256"],

        "silver_publication_sha256":
            run["silver_publication_sha256"],

        "base_snapshot": artifact,

        "contract": contract,

        "reviewer": approval["reviewer"],
        "review_reason": approval["reason"],

        "revision_prefix":
            "silver_correction_revision_v4/"
            + suffix
            + "/execution_id="
            + execution_id,

        "ops": proposal["ops"],
    }
