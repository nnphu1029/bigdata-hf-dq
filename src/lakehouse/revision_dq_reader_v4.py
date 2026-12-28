"""Verified DQ input for a registered correction revision."""

import re

from sqlalchemy import text

from lakehouse.dq_reader import DQReader

from lakehouse.dq_publication_v4 import (
    read_published as read_dq_publication,
)

from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.review_control_v4 import RUN

from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_artifact(s3, artifact):

    receipt = artifact["delta_log_receipt"]

    require(
        artifact["path"].startswith("s3a://silver/")
        and type(artifact["version"]) is int
        and artifact["version"] >= 0,
        "Invalid Delta artifact",
    )

    expected_key = (
        artifact["path"].removeprefix("s3a://silver/")
        + f"/_delta_log/{artifact['version']:020d}.json"
    )

    require(
        receipt["key"] == expected_key,
        "Delta log path mismatch",
    )

    head = s3.head_object(
        Bucket="silver",
        Key=expected_key,
    )

    require(
        head["ETag"] == receipt["etag"]
        and head["ContentLength"] == receipt["size_bytes"]
        and head.get("VersionId") == receipt.get("version_id"),
        "Delta artifact changed",
    )


def build_revision_contract(
    conn,
    s3,
    execution_id,
    dq_run_id,
    *,
    allow_partial=False,
    allow_closed=False,
):

    for value in (execution_id, dq_run_id):
        require(
            re.fullmatch(r"[a-f0-9]{32}", value),
            "Invalid identifier",
        )

    row = conn.execute(text(f"""
        SELECT e.*, r.status AS run_status
        FROM {EXECUTION} e
        JOIN {RUN} r USING (correction_run_id)
        WHERE e.execution_id = :id
    """), {"id": execution_id}).mappings().one()

    require(
        row["status"] == "APPLIED"
        and (
            row["run_status"] == "APPLIED_RECHECK_REQUIRED"
            or (allow_closed and row["run_status"] == "CLOSED")
        ),
        "Execution is not eligible for DQ recheck",
    )

    prefix = row["revision_prefix"]

    require(
        row["plan_key"] == prefix + "/execution_plan.json"
        and row["result_manifest_key"]
        == prefix + "/revision_manifest.json",
        "Execution path mismatch",
    )

    plan = read_json(
        s3, row["plan_key"], row["plan_sha256"]
    )

    revision = read_json(
        s3,
        row["result_manifest_key"],
        row["result_manifest_sha256"],
    )

    for field in (
        "execution_id",
        "correction_run_id",
        "proposal_id",
        "proposal_sha256",
        "operations_sha256",
        "operation_count",
        "revision_prefix",
    ):
        require(
            plan[field] == row[field],
            f"Execution identity mismatch: {field}",
        )

    require(
        revision["status"] == "PUBLISHED_PENDING_DQ_RECHECK"
        and revision["execution_id"] == execution_id
        and revision["correction_run_id"]
        == row["correction_run_id"]
        and revision["identity"] == plan["identity"]
        and revision["execution_plan_sha256"] == digest(plan)
        and revision["receipt"]["base_mutations"] == 0
        and plan["base_mutations_allowed"] is False,
        "Invalid correction revision",
    )

    operation = plan["operation"]

    require(
        operation in {"delete", "update"},
        "Unsupported correction operation",
    )

    identity = plan["identity"]

    base_identity = {
        name: identity[name]
        for name in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
            "dq_run_id",
        )
    }

    from lakehouse.correction_input_resolver_v4 import (
        resolve_inputs,
    )

    base, before, parent_execution_id = resolve_inputs(
        s3,
        **base_identity,
        allow_partial=allow_partial,
    )

    require(
        parent_execution_id
        == plan["contract"].get("predecessor_execution_id"),
        "Parent execution identity mismatch",
    )

    if parent_execution_id is not None:
        require(
            revision.get("parent_execution_id")
            == parent_execution_id,
            "Revision parent reference mismatch",
        )

    require(
        base["publication_sha256"]
        == plan["silver_publication_sha256"]
        == revision["parent_silver_publication_sha256"],
        "Parent Silver identity mismatch",
    )

    require(
        digest(before)
        == plan["dq_manifest_sha256"]
        == revision["previous_dq_manifest_sha256"],
        "Previous DQ publication mismatch",
    )

    require(
        base["artifacts"] == plan["contract"]["silver_artifacts"]
        and base["tables"] == plan["contract"]["tables"],
        "Original snapshot contract changed",
    )

    table = plan["table"]
    lineage = f"_{table}_lineage"

    expected_counts = dict(base["tables"])
    if operation == "delete":
        expected_counts[table] -= plan["operation_count"]

    require(
        revision["tables"] == expected_counts,
        "Revision record count mismatch",
    )

    artifacts = revision["artifacts"]

    require(
        set(artifacts) == set(base["artifacts"]),
        "Revision artifact set mismatch",
    )

    for name, artifact in artifacts.items():

        if name == table:

            require(
                artifact["path"]
                == f"s3a://silver/{prefix}/tables/{table}"
                and artifact["version"] == 0,
                "Invalid revised table",
            )

        elif name == lineage and operation == "delete":

            require(
                artifact["path"]
                == f"s3a://silver/{prefix}/lineage/{lineage}"
                and artifact["version"] == 0,
                "Invalid revised lineage",
            )

        else:

            require(
                artifact == base["artifacts"][name],
                f"Unexpected artifact change: {name}",
            )

        verify_artifact(s3, artifact)

    receipt = revision["receipt"]

    require(
        receipt["execution_id"] == execution_id
        and receipt["plan_sha256"] == digest(plan)
        and receipt["table"] == table
        and receipt["source_rows"] == base["tables"][table]
        and receipt["result_rows"] == expected_counts[table],
        "Correction receipt identity mismatch",
    )

    if operation == "delete":

        audit = revision["correction_lineage"]
        audit_relative = "delete_lineage"

        require(
            receipt["deleted_records"] == plan["operation_count"]
            and receipt["redirect_rows"] == receipt["deleted_records"],
            "DELETE receipt mismatch",
        )

    else:

        audit = revision["update_audit"]
        audit_relative = "update_audit"

        require(
            receipt["updated_operations"] == plan["operation_count"]
            and receipt["updated_records"] * 2
            == receipt["updated_operations"]
            and receipt["audit_rows"] == receipt["updated_records"]
            and receipt["result_version"] == 0,
            "UPDATE receipt mismatch",
        )

    require(
        audit["path"] == f"s3a://silver/{prefix}/{audit_relative}"
        and audit["version"] == 0,
        "Invalid correction audit artifact",
    )

    verify_artifact(s3, audit)

    contract = {
        **base,

        "dq_run_id": dq_run_id,

        "publication_sha256":
            row["result_manifest_sha256"],

        "tables": revision["tables"],
        "artifacts": artifacts,

        "output_prefix": (
            prefix + f"/dq_recheck/dq_run_id={dq_run_id}"
        ),
    }

    print("[PASS] Execution ledger identity")
    print("[PASS] Revision manifest integrity")
    print("[PASS] Previous DQ publication")
    print("[PASS] Parent Silver publication")
    print("[PASS] Revision record counts")
    print("[PASS] Delta artifact receipts")

    return contract, before
