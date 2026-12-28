"""Resolve original or verified revision DQ publications."""

from sqlalchemy import text
from botocore.exceptions import ClientError

from hf_omop_demo.db import get_engine

from lakehouse.dq_reader import DQReader
from lakehouse.dq_results_reader_v4 import DQResultsReader

from lakehouse.silver_publication_v4 import (
    identity_prefix,
    read_json,
)

from lakehouse.validation_contract_v4 import digest


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def resolve_inputs(s3, **identity):

    prefix = identity_prefix(
        identity["source"],
        identity["batch_id"],
        identity["approval_id"],
        identity["attempt_id"],
    )

    dq_run_id = identity["dq_run_id"]

    key = (
        f"dq_v1/{prefix}/dq_run_id={dq_run_id}/manifest.json"
    )

    # Preserve the existing B3 input path.
    try:

        s3.head_object(Bucket="silver", Key=key)

    except ClientError as exc:

        if exc.response["Error"]["Code"] not in (
            "404", "NoSuchKey", "NotFound"
        ):
            raise

    else:

        silver = DQReader(s3, **identity).contract
        dq = DQResultsReader(s3, **identity).manifest

        return silver, dq, None

    # Resolve only registered and verified revision runs.
    from lakehouse.recheck_ledger_v4 import LEDGER

    from lakehouse.revision_dq_reader_v4 import (
        build_revision_contract,
    )

    from lakehouse.dq_publication_v4 import build_manifest

    engine = get_engine()

    try:

        with engine.connect() as conn:

            row = conn.execute(text(f"""
                SELECT *
                FROM {LEDGER}
                WHERE dq_run_id = :id
            """), {"id": dq_run_id}).mappings().first()

            if row is None:

                return resolve_rollback_input(
                    conn, s3, identity
                )

            execution_id = row["execution_id"]

            silver, before = build_revision_contract(
                conn,
                s3,
                execution_id,
                dq_run_id,
                allow_partial=identity.get(
                    "allow_partial", False
                ),
                allow_closed=True,
            )

            require(
                row["manifest_key"]
                == silver["output_prefix"] + "/manifest.json",
                "Recheck manifest path mismatch",
            )

            dq = read_json(
                s3,
                row["manifest_key"],
                row["manifest_sha256"],
            )

            comparison = read_json(
                s3,
                row["comparison_key"],
                row["comparison_sha256"],
            )

            require(
                comparison["status"] == "VERIFIED"
                and comparison["execution_id"] == execution_id
                and comparison["dq_run_id"] == dq_run_id
                and comparison["recheck_manifest_sha256"]
                == row["manifest_sha256"]
                and comparison["revision_manifest_sha256"]
                == silver["publication_sha256"],
                "Revision comparison verification failed",
            )

            expected = build_manifest(s3, silver)

            expected.update({
                "input_mode": "CORRECTION_REVISION",
                "execution_id": execution_id,
                "revision_manifest_sha256":
                    silver["publication_sha256"],
                "previous_dq_manifest_sha256": digest(before),
            })

            require(
                digest(expected) == digest(dq),
                "Revision DQ publication changed",
            )

            for field in (
                "source", "batch_id", "approval_id",
                "attempt_id", "dq_run_id",
            ):

                require(
                    silver[field] == identity[field]
                    and dq[field] == identity[field],
                    f"Revision identity mismatch: {field}",
                )

            return silver, dq, execution_id

    finally:
        engine.dispose()


def resolve_rollback_input(conn, s3, identity):

    from lakehouse.rollback_revision_v4 import ROLLBACK
    from lakehouse.run_rollback_recheck_v4 import resolve_rollback
    from lakehouse.dq_publication_v4 import build_manifest

    exists = conn.execute(text(
        "SELECT to_regclass(:name)"
    ), {"name": ROLLBACK}).scalar_one()

    require(
        exists is not None,
        "Verified DQ run not found",
    )

    row = conn.execute(text(f"""
        SELECT *
        FROM {ROLLBACK} rb
        WHERE to_jsonb(rb)->>'dq_run_id' = :id
          AND rb.status = 'VERIFIED'
    """), {
        "id": identity["dq_run_id"],
    }).mappings().one_or_none()

    require(
        row is not None,
        "Verified rollback DQ run not found",
    )

    silver, parent_dq, rollback = resolve_rollback(
        conn,
        s3,
        row["rollback_id"],
        identity["dq_run_id"],
        allow_verified=True,
    )

    require(
        row["recheck_manifest_key"]
        == silver["output_prefix"] + "/manifest.json"
        and row["comparison_key"]
        == silver["output_prefix"] + "/comparison_manifest.json",
        "Rollback DQ publication path mismatch",
    )

    dq = read_json(
        s3,
        row["recheck_manifest_key"],
        row["recheck_manifest_sha256"],
    )

    comparison = read_json(
        s3,
        row["comparison_key"],
        row["comparison_sha256"],
    )

    expected = build_manifest(s3, silver)

    expected.update({
        "input_mode": "ROLLBACK_REVISION",
        "rollback_id": row["rollback_id"],
        "rollback_manifest_sha256":
            silver["publication_sha256"],
        "restore_dq_manifest_sha256":
            digest(parent_dq),
    })

    require(
        digest(expected) == digest(dq),
        "Rollback DQ publication changed",
    )

    require(
        comparison["status"] == "VERIFIED"
        and comparison["rollback_id"] == row["rollback_id"]
        and comparison["dq_run_id"] == identity["dq_run_id"]
        and comparison["rollback_manifest_sha256"]
        == silver["publication_sha256"]
        and comparison["dq_manifest_sha256"] == digest(dq)
        and comparison["restore_dq_manifest_sha256"]
        == digest(parent_dq)
        and comparison["comparison"]["rules_compared"] == 33
        and comparison["comparison"]["expected_artifact"]
        == parent_dq["artifacts"]["rule_summary"]
        and comparison["comparison"]["actual_artifact"]
        == dq["artifacts"]["rule_summary"],
        "Rollback comparison verification failed",
    )

    require(
        not silver["partial"]
        or identity.get("allow_partial", False),
        "Partial rollback not authorized",
    )

    for key in (
        "source", "batch_id", "approval_id",
        "attempt_id", "dq_run_id",
    ):

        require(
            identity[key] == silver[key] == dq[key],
            "Rollback identity mismatch",
        )

    return silver, dq, row["execution_id"]
