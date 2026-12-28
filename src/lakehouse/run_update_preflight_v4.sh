#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")/../.."

source "$HOME/.config/medharmoniq/metadata.env"

set -a
source "$HOME/.config/medharmoniq/s3.env"
set +a

export PYTHONPATH="$PWD/src"
export EXECUTION_ID="${1:?Execution ID required}"
export UPDATE_RULE="${2:-CONDITION_DATE_ORDER}"

TMP="$(mktemp -d /tmp/medharmoniq-plan.XXXXXXXX)"
trap 'rm -rf "$TMP"' EXIT

export MEDHARMONIQ_PLAN_FILE="$TMP/plan.json"
export MEDHARMONIQ_ENABLE_IF=0

python - <<'PY'
import os
import json
import hashlib

from pathlib import Path
from sqlalchemy import text

from hf_omop_demo.db import get_engine

from lakehouse.bronze_reader import get_s3_client
from lakehouse.statistical_ledger_v4 import lock

from lakehouse.execution_publication_v4 import EXECUTION
from lakehouse.recheck_ledger_v4 import LEDGER

from lakehouse.review_reader_v4 import read_verified_proposals

from lakehouse.revision_dq_reader_v4 import (
    build_revision_contract,
    verify_artifact,
    require,
)

from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest, MAX_BYTES

rules = {
    "CONDITION_DATE_ORDER": "condition_occurrence",
    "DRUG_DATE_ORDER": "drug_exposure",
}

rule = os.environ["UPDATE_RULE"]
table = rules[rule]
execution_id = os.environ["EXECUTION_ID"]

engine = get_engine()
s3 = get_s3_client()

try:

    with engine.begin() as conn:

        lock(conn)

        row = conn.execute(text(f"""
            SELECT e.plan_key, e.plan_sha256,
                   r.dq_run_id, r.manifest_key,
                   r.manifest_sha256,
                   r.comparison_key,
                   r.comparison_sha256
            FROM {EXECUTION} e
            JOIN {LEDGER} r USING (execution_id)
            WHERE execution_id = :id
        """), {"id": execution_id}).mappings().one()

        contract, _ = build_revision_contract(
            conn,
            s3,
            execution_id,
            row["dq_run_id"],
            allow_partial=True,
        )

        comparison = read_json(
            s3,
            row["comparison_key"],
            row["comparison_sha256"],
        )

        require(
            comparison["status"] == "VERIFIED"
            and comparison["execution_id"] == execution_id
            and comparison["dq_run_id"] == row["dq_run_id"]
            and comparison["recheck_manifest_sha256"]
            == row["manifest_sha256"]
            and comparison["revision_manifest_sha256"]
            == contract["publication_sha256"],
            "Invalid predecessor recheck",
        )

        dq = read_json(
            s3,
            row["manifest_key"],
            row["manifest_sha256"],
        )

        require(
            row["manifest_key"]
            == contract["output_prefix"] + "/manifest.json"
            and dq["publication_sha256"]
            == contract["publication_sha256"]
            and dq["dq_run_id"] == row["dq_run_id"],
            "DQ revision identity mismatch",
        )

        previous = read_json(
            s3, row["plan_key"], row["plan_sha256"]
        )

        snapshot = read_verified_proposals(
            s3, previous["proposal_manifest_key"]
        )

        require(
            snapshot["manifest_sha256"]
            == previous["proposal_manifest_sha256"],
            "Original proposals changed",
        )

        manifest = read_json(
            s3,
            previous["proposal_manifest_key"],
            previous["proposal_manifest_sha256"],
        )

        key = manifest["proposals_key"]

        response = s3.get_object(
            Bucket="silver", Key=key
        )

        body = response["Body"]

        try:
            payload = body.read(MAX_BYTES + 1)
        finally:
            body.close()

        require(
            0 < len(payload) <= MAX_BYTES
            and hashlib.sha256(payload).hexdigest()
            == manifest["proposals_sha256"],
            "Invalid proposal publication",
        )

        proposals = [
            json.loads(line)
            for line in payload.splitlines()
            if line.strip()
        ]

        matches = [
            item for item in proposals
            if item["rule_id"] == rule
        ]

        require(
            len(matches) == 1,
            "UPDATE candidate not unique",
        )

        proposal = matches[0]
        artifact = contract["artifacts"][table]

        require(
            artifact
            == previous["contract"]["silver_artifacts"][table]
            and artifact["version"] == proposal["delta_version"],
            "Target table changed since proposal generation",
        )

        plan = {
            "mode": "READ_ONLY_UPDATE_PREFLIGHT",
            "rule_id": rule,
            "proposal_digest": digest(proposal),
            "proposals_path": "s3a://silver/" + key,
            "source_count": contract["tables"][table],
            "base_snapshot": artifact,
            "lineage": contract["artifacts"][f"_{table}_lineage"],
            "rule_issues": dq["artifacts"]["rule_issues"],
        }

        for name in (
            "base_snapshot", "lineage", "rule_issues"
        ):
            verify_artifact(s3, plan[name])

        Path(
            os.environ["MEDHARMONIQ_PLAN_FILE"]
        ).write_text(json.dumps(plan))

        print("[PASS] Previous correction verified")
        print("[PASS] Current Silver revision identity")
        print("[PASS] Original proposal integrity")
        print("[PASS] Target table unchanged")

finally:

    s3.close()
    engine.dispose()
PY

chmod 755 "$TMP"
chmod 644 "$MEDHARMONIQ_PLAN_FILE"

bash src/lakehouse/run_spark.sh \
    update_preflight_v4.py 2>&1 |
awk '
/^[0-9]{2}\/[0-9]{2}\/[0-9]{2}.* (INFO|DEBUG) / {next}
/^\[Stage [0-9]+:/ {next}
{print}
'
