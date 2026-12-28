"""Read verified DQ recheck and comparison results."""

from sqlalchemy import text

from lakehouse.recheck_ledger_v4 import LEDGER

from lakehouse.revision_dq_reader_v4 import (
    build_revision_contract,
    require,
)

from lakehouse.silver_publication_v4 import read_json
from lakehouse.dq_publication_v4 import build_manifest
from lakehouse.validation_contract_v4 import digest


def read_verified_recheck(conn, s3, execution_id):

    registered = conn.execute(text(f"""
        SELECT *
        FROM {LEDGER}
        WHERE execution_id = :id
    """), {
        "id": execution_id,
    }).mappings().one_or_none()

    require(
        registered is not None,
        "Verified recheck not registered",
    )

    dq_run_id = registered["dq_run_id"]

    contract, before = build_revision_contract(
        conn,
        s3,
        execution_id,
        dq_run_id,
        allow_partial=True,
        allow_closed=True,
    )

    require(
        registered["manifest_key"]
        == contract["output_prefix"] + "/manifest.json"
        and registered["comparison_key"]
        == contract["output_prefix"] + "/comparison_manifest.json",
        "Recheck artifact path mismatch",
    )

    after = read_json(
        s3,
        registered["manifest_key"],
        registered["manifest_sha256"],
    )

    comparison = read_json(
        s3,
        registered["comparison_key"],
        registered["comparison_sha256"],
    )

    expected = build_manifest(s3, contract)

    expected.update({
        "input_mode": "CORRECTION_REVISION",
        "execution_id": execution_id,
        "revision_manifest_sha256": contract["publication_sha256"],
        "previous_dq_manifest_sha256": digest(before),
    })

    require(
        digest(after) == digest(expected),
        "DQ recheck publication mismatch",
    )

    require(
        comparison["status"] == "VERIFIED"
        and comparison["execution_id"] == execution_id
        and comparison["dq_run_id"] == dq_run_id
        and comparison["revision_manifest_sha256"]
        == contract["publication_sha256"]
        and comparison["previous_dq_manifest_sha256"]
        == digest(before)
        and comparison["recheck_manifest_sha256"]
        == registered["manifest_sha256"],
        "Comparison lineage mismatch",
    )

    receipt = comparison["comparison"]
    rules = receipt["rules"]

    require(
        receipt["before_artifact"]
        == before["artifacts"]["rule_summary"]
        and receipt["after_artifact"]
        == after["artifacts"]["rule_summary"],
        "Comparison artifact mismatch",
    )

    require(
        len(rules) == 33
        and len({row["rule_id"] for row in rules}) == 33
        and receipt["regressed_rules"] == 0
        and all(
            row["before"] >= row["after"] >= 0
            and row["reduction"] == row["before"] - row["after"]
            for row in rules
        ),
        "Invalid DQ comparison",
    )

    return {
        "execution_id": execution_id,
        "dq_run_id": dq_run_id,
        "manifest_sha256": registered["manifest_sha256"],
        "comparison_sha256": registered["comparison_sha256"],
        "before": before,
        "after": after,
        "comparison": receipt,
    }


def read_verified_rollback(conn, s3, execution_id):
    from lakehouse.rollback_revision_v4 import ROLLBACK
    from lakehouse.run_rollback_recheck_v4 import resolve_rollback

    row = conn.execute(text(f"""
        SELECT *
        FROM {ROLLBACK}
        WHERE execution_id = :id
          AND status = 'VERIFIED'
    """), {"id": execution_id}).mappings().one()

    rollback_id = row["rollback_id"]
    dq_run_id = row["dq_run_id"]

    contract, parent_dq, rollback = resolve_rollback(
        conn, s3, rollback_id, dq_run_id,
        allow_verified=True,
    )

    require(
        row["recheck_manifest_key"]
        == contract["output_prefix"] + "/manifest.json"
        and row["comparison_key"]
        == contract["output_prefix"] + "/comparison_manifest.json",
        "Rollback artifact path mismatch",
    )

    manifest = read_json(
        s3,
        row["recheck_manifest_key"],
        row["recheck_manifest_sha256"],
    )

    report = read_json(
        s3,
        row["comparison_key"],
        row["comparison_sha256"],
    )

    expected = build_manifest(s3, contract)

    expected.update({
        "input_mode": "ROLLBACK_REVISION",
        "rollback_id": rollback_id,
        "rollback_manifest_sha256":
            contract["publication_sha256"],
        "restore_dq_manifest_sha256": digest(parent_dq),
    })

    require(
        digest(manifest) == digest(expected),
        "Rollback DQ publication mismatch",
    )

    require(
        report["status"] == "VERIFIED"
        and report["rollback_id"] == rollback_id
        and report["dq_run_id"] == dq_run_id
        and report["rollback_manifest_sha256"]
            == contract["publication_sha256"]
        and report["dq_manifest_sha256"]
            == digest(manifest)
        and report["restore_dq_manifest_sha256"]
            == digest(parent_dq),
        "Rollback comparison lineage mismatch",
    )

    receipt = report["comparison"]

    require(
        receipt["rules_compared"] == 33
        and receipt["expected_artifact"]
            == parent_dq["artifacts"]["rule_summary"]
        and receipt["actual_artifact"]
            == manifest["artifacts"]["rule_summary"]
        and receipt["target_rule"] == rollback["rule_id"],
        "Invalid rollback comparison",
    )

    return {
        "execution_id": execution_id,
        "rollback_id": rollback_id,
        "dq_run_id": dq_run_id,
        "after": manifest,
    }
