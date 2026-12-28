#!/usr/bin/env bash

set -euo pipefail

cd "$(dirname "$0")/../.."

source "$HOME/.config/medharmoniq/metadata.env"

set -a
source "$HOME/.config/medharmoniq/s3.env"
set +a

export PYTHONPATH="$PWD/src"

export EXECUTION_ID="${1:?Execution ID required}"
export DQ_RUN_ID="${2:?DQ run ID required}"
export RECHECK_SHA="${3:?Recheck manifest SHA required}"

TMP="$(mktemp -d /tmp/medharmoniq-plan.XXXXXXXX)"
trap 'rm -rf "$TMP"' EXIT

export MEDHARMONIQ_PLAN_FILE="$TMP/plan.json"
export MEDHARMONIQ_ENABLE_IF=0

python - <<'PY'
import os
import json
from sqlalchemy import text
from pathlib import Path

from hf_omop_demo.db import get_engine
from lakehouse.bronze_reader import get_s3_client
from lakehouse.statistical_ledger_v4 import lock
from lakehouse.execution_publication_v4 import EXECUTION


from lakehouse.revision_dq_reader_v4 import (
    build_revision_contract,
    verify_artifact,
    require,
)

from lakehouse.dq_publication_v4 import build_manifest
from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest

engine = get_engine()
s3 = get_s3_client()

try:

    with engine.begin() as conn:

        lock(conn)

        contract, before = build_revision_contract(
            conn,
            s3,
            os.environ["EXECUTION_ID"],
            os.environ["DQ_RUN_ID"],
            allow_partial=True,
        )

        after = read_json(
            s3,
            contract["output_prefix"] + "/manifest.json",
            os.environ["RECHECK_SHA"],
        )

        expected = build_manifest(s3, contract)

        expected.update({
            "input_mode": "CORRECTION_REVISION",
            "execution_id": os.environ["EXECUTION_ID"],
            "revision_manifest_sha256":
                contract["publication_sha256"],
            "previous_dq_manifest_sha256": digest(before),
        })

        require(
            digest(after) == digest(expected),
            "Recheck publication mismatch",
        )

        artifacts = {
            "before": before["artifacts"]["rule_summary"],
            "after": after["artifacts"]["rule_summary"],
        }

        for artifact in artifacts.values():
            verify_artifact(s3, artifact)

        registered = conn.execute(text(f"""
            SELECT plan_key, plan_sha256
            FROM {EXECUTION}
            WHERE execution_id = :id
        """), {
            "id": os.environ["EXECUTION_ID"],
        }).mappings().one()

        execution_plan = read_json(
            s3,
            registered["plan_key"],
            registered["plan_sha256"],
        )

        plan = {
            **artifacts,
            "target_rule": execution_plan["rule_id"],
        }

        Path(
            os.environ["MEDHARMONIQ_PLAN_FILE"]
        ).write_text(json.dumps(plan))

        print("[PASS] Before and after DQ publications")

finally:

    s3.close()
    engine.dispose()
PY

chmod 755 "$TMP"
chmod 644 "$MEDHARMONIQ_PLAN_FILE"

bash src/lakehouse/run_spark.sh \
    compare_dq_revision_v4.py 2>&1 |
awk '
/^[0-9]{2}\/[0-9]{2}\/[0-9]{2}.* (INFO|DEBUG) / {next}
/^\[Stage [0-9]+:/ {next}
{print}
'
