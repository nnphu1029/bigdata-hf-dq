"""Verify and register manual correction proposals."""

import hashlib
import json
import re

from pathlib import Path

from sqlalchemy import text

from hf_omop_demo.schema_spec import SCHEMA_SPEC

from lakehouse.statistical_ledger_v4 import (
    lock,
    latest_decision,
)

from lakehouse.review_control_v4 import (
    RUN,
    PROPOSAL,
    init_review_ledger_v4,
    register_run,
    append_decision,
)

from lakehouse.review_reader_v4 import (
    read_verified_proposals,
)

from lakehouse.manual_edit_policy_v4 import (
    build_manual_proposal,
)

from lakehouse.silver_publication_v4 import read_json, write_once
from lakehouse.correction_storage_v4 import read_json_rows
from lakehouse.validation_contract_v4 import digest


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):

    if not condition:
        raise ValueError(message)


def init_manual_review(engine):

    init_review_ledger_v4(engine)

    with engine.begin() as conn:

        lock(conn)

        conn.exec_driver_sql(f"""
            ALTER TABLE {PROPOSAL}
            ADD COLUMN IF NOT EXISTS
                payload_manifest_key TEXT
        """)

        conn.exec_driver_sql(f"""
            ALTER TABLE {PROPOSAL}
            ADD COLUMN IF NOT EXISTS
                payload_manifest_sha256 VARCHAR(64)
        """)


def read_manual_proposal(
    s3, key, snapshot, *, manifest=None,
):

    if manifest is None:
        manifest = read_json(s3, key)

    require(
        manifest["status"] == "PENDING_REVIEW"
        and manifest["cdm_mutations"] == 0,
        "Manual proposal not reviewable",
    )

    proposal = manifest["proposal"]

    manual_id = proposal["manual_proposal_id"]

    require(
        bool(re.fullmatch(r"[a-f0-9]{32}", manual_id)),
        "Invalid manual proposal ID",
    )

    selection_key = manifest["selection_manifest_key"]

    selection = read_json(
        s3, selection_key
    )

    require(
        selection["status"] == "CANDIDATES_PREPARED"
        and selection["proposal_manifest_key"]
        == snapshot["manifest_key"]
        and selection["proposal_manifest_sha256"]
        == snapshot["manifest_sha256"]
        and selection["identity"] == snapshot["identity"]
        and manifest["identity"] == snapshot["identity"],
        "Manual selection identity mismatch",
    )

    require(
        digest(selection)
        == proposal["selection_manifest_sha256"],
        "Manual selection changed",
    )

    prefix = selection_key.rsplit("/", 1)[0]

    expected_key = (
        "manual_proposals_v4/"
        + prefix.split("/", 1)[1]
        + "/manual_proposal_id="
        + manual_id
        + "/manifest.json"
    )

    require(
        key == expected_key,
        "Manual proposal path mismatch",
    )

    context_key = manifest["context_manifest_key"]

    context_manifest = read_json(
        s3,
        context_key,
        manifest["context_manifest_sha256"],
    )

    require(
        context_manifest["status"] == "CONTEXT_PREPARED"
        and context_manifest["selection_manifest_key"]
        == selection_key
        and context_manifest["selection_manifest_sha256"]
        == digest(selection),
        "Invalid manual context identity",
    )

    context_prefix = (
        prefix
        + "/contexts/context_id="
        + context_manifest["context_id"]
    )

    require(
        context_manifest["context_prefix"]
        == context_prefix
        and context_key == context_prefix + "/manifest.json",
        "Manual context path mismatch",
    )

    s3.head_object(
        Bucket="silver",
        Key=context_prefix + "/data/_SUCCESS",
    )

    rows = read_json_rows(
        s3, context_prefix + "/data/"
    )

    require(
        len(rows) == 1,
        "Invalid manual context coverage",
    )

    payload = rows[0]["context_json"]

    actual_sha = hashlib.sha256(
        payload.encode("utf-8")
    ).hexdigest()

    require(
        actual_sha == rows[0]["context_sha256"]
        == context_manifest["context_sha256"],
        "Manual context checksum mismatch",
    )

    context = json.loads(payload)

    require(
        context["context_id"]
        == context_manifest["context_id"]
        and context["selection_manifest_sha256"]
        == digest(selection),
        "Manual context changed",
    )

    require(
        set(context["before_row"])
        == set(SCHEMA_SPEC["measurement"]["columns"]),
        "Incomplete measurement snapshot",
    )

    artifact = snapshot["contract"][
        "silver_artifacts"
    ]["measurement"]

    require(
        context["delta_version"]
        == artifact["version"],
        "Manual snapshot version changed",
    )

    config = (
        ROOT / "src/lakehouse"
        / "dq_config/unit_mapping.csv"
    )

    require(
        hashlib.sha256(config.read_bytes()).hexdigest()
        == context["unit_config_sha256"],
        "Unit configuration changed",
    )

    # Rebuild the exact proposal from the
    # verified reviewed context, not arbitrary operations.

    candidate = context["candidate"]

    column = (
        "unit_source_value"
        if candidate["kind"] == "MEASUREMENT_UNIT_UNMAPPED"
        else "value_as_number"
    )

    new_values = [
        op["new"]
        for op in proposal["ops"]
        if op["column"] == column
    ]

    require(
        len(new_values) == 1,
        "Invalid manual correction value",
    )

    confirmation = proposal.get(
        "confirm_existing_unit"
    )

    require(
        type(confirmation) is bool,
        "Missing manual unit confirmation",
    )

    rebuilt = build_manual_proposal(
        context,
        new_values[0],
        proposal["reviewer"],
        proposal["reason"],
        proposal["source_ref"],
        confirm_existing_unit=confirmation,
    )

    rebuilt["manual_proposal_id"] = manual_id

    require(
        rebuilt == proposal,
        "Manual proposal differs from validated policy",
    )

    metadata = {
        "proposal_id": "manual:" + manual_id,
        "group_id": proposal["group_id"],
        "rule_id": proposal["rule_id"],
        "origin": "manual",
        "risk": proposal["risk"],
        "ops_count": proposal["operation_count"],
        "proposal_sha256": digest(proposal),
        "operations_sha256": digest(proposal["ops"]),
        "payload_manifest_key": key,
        "payload_manifest_sha256": digest(manifest),
    }

    return proposal, metadata, context_manifest


def register_manual_row(conn, run_id, metadata):

    status = conn.execute(text(f"""
        SELECT status FROM {RUN}
        WHERE correction_run_id = :id
        FOR UPDATE
    """), {
        "id": run_id
    }).scalar_one_or_none()

    require(
        status == "OPEN",
        "Correction run is not open",
    )

    conn.execute(text(f"""
        INSERT INTO {PROPOSAL} (
            correction_run_id,
            proposal_id,
            group_id,
            rule_id,
            origin,
            risk,
            ops_count,
            proposal_sha256,
            operations_sha256,
            payload_manifest_key,
            payload_manifest_sha256
        ) VALUES (
            :run_id,
            :proposal_id,
            :group_id,
            :rule_id,
            :origin,
            :risk,
            :ops_count,
            :proposal_sha256,
            :operations_sha256,
            :payload_manifest_key,
            :payload_manifest_sha256
        )
        ON CONFLICT DO NOTHING
    """), {
        **metadata,
        "run_id": run_id,
    })

    row = conn.execute(text(f"""
        SELECT *
        FROM {PROPOSAL}
        WHERE correction_run_id = :run_id
          AND proposal_id = :proposal_id
    """), {
        "run_id": run_id,
        "proposal_id": metadata["proposal_id"],
    }).mappings().one()

    require(
        all(
            row[field] == value
            for field, value in metadata.items()
        ),
        "Registered manual proposal changed",
    )


def record_manual_decision(
    engine,
    s3,
    agent_manifest_key,
    manual_manifest_key,
    shown_sha256,
    decision,
    reviewer,
    reason,
):

    init_manual_review(engine)

    with engine.begin() as conn:

        lock(conn)

        snapshot = read_verified_proposals(
            s3, agent_manifest_key
        )

        register_run(conn, snapshot)

        proposal, metadata, _ = read_manual_proposal(
            s3,
            manual_manifest_key,
            snapshot,
        )

        require(
            metadata["proposal_sha256"] == shown_sha256,
            "Manual proposal changed since inspection",
        )

        if decision == "approved_pending_apply":

            verification = latest_decision(
                conn,
                snapshot["dq_run_id"],
                proposal["issue_id"],
            )

            require(
                not verification
                or verification["decision"] != "verified_valid",
                "Finding already verified as valid",
            )

        register_manual_row(
            conn,
            snapshot["correction_run_id"],
            metadata,
        )

        append_decision(
            conn,
            snapshot["correction_run_id"],
            metadata["proposal_id"],
            shown_sha256,
            decision,
            reviewer,
            reason,
        )


def publish_manual_from_context(
    s3,
    snapshot,
    selection_key,
    context_key,
    context_manifest_sha256,
    manual_id,
    value,
    reviewer,
    reason,
    source_ref,
    *,
    confirm_existing_unit=False,
):
    """Publish a proposal using an existing verified context.

    Does not launch Spark or modify CDM data.
    """

    require(
        bool(re.fullmatch(r"[a-f0-9]{32}", manual_id)),
        "Invalid manual proposal ID",
    )

    root = snapshot["manifest_key"].rsplit("/", 1)[0]

    require(
        root.startswith("correction_proposals_v4/"),
        "Invalid correction snapshot",
    )

    selection_root = (
        "manual_candidates_v4/" + root.split("/", 1)[1]
    )

    require(
        bool(re.fullmatch(
            re.escape(selection_root)
            + r"/selection_id=[a-f0-9]{32}/manifest\.json",
            selection_key,
        )),
        "Invalid selection path",
    )

    prefix = selection_key.rsplit("/", 1)[0]

    require(
        bool(re.fullmatch(
            re.escape(prefix)
            + r"/contexts/context_id=[a-f0-9]{32}/manifest\.json",
            context_key,
        )),
        "Invalid context path",
    )

    selection = read_json(s3, selection_key)

    context_manifest = read_json(
        s3,
        context_key,
        context_manifest_sha256,
    )

    context_prefix = context_key.rsplit("/", 1)[0]

    s3.head_object(
        Bucket="silver",
        Key=context_prefix + "/data/_SUCCESS",
    )

    rows = read_json_rows(
        s3, context_prefix + "/data/"
    )

    require(
        len(rows) == 1,
        "Invalid context coverage",
    )

    payload = rows[0]["context_json"]

    require(
        hashlib.sha256(payload.encode("utf-8")).hexdigest()
        == context_manifest["context_sha256"]
        == rows[0]["context_sha256"],
        "Context checksum mismatch",
    )

    context = json.loads(payload)

    proposal = build_manual_proposal(
        context,
        value,
        reviewer,
        reason,
        source_ref,
        confirm_existing_unit=confirm_existing_unit,
    )

    proposal["manual_proposal_id"] = manual_id

    key = (
        "manual_proposals_v4/"
        + prefix.split("/", 1)[1]
        + "/manual_proposal_id="
        + manual_id
        + "/manifest.json"
    )

    manifest = {
        "schema_version": 1,
        "status": "PENDING_REVIEW",
        "identity": selection["identity"],
        "context_manifest_key": context_key,
        "context_manifest_sha256": digest(context_manifest),
        "selection_manifest_key": selection_key,
        "proposal": proposal,
        "cdm_mutations": 0,
    }

    # Reuse the existing review policy before publication.
    _, metadata, _ = read_manual_proposal(
        s3, key, snapshot, manifest=manifest,
    )

    write_once(s3, key, manifest)

    return metadata
