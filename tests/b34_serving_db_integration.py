import hashlib
import json
import uuid
from copy import deepcopy
from unittest.mock import patch
from fastapi import HTTPException
from sqlalchemy import text
from api.routers import dq_serving as api
from hf_omop_demo.db import get_engine
from lakehouse.dq_serving_v4 import verified_serving_replay

def check(value, label):
    if not value:
        raise RuntimeError(label)
    print("PASS:", label)

run = uuid.uuid4().hex

manifest = {
    "dq_run_id": run,
    "status": "PUBLISHED",
    "artifacts": {
        "issues_detail": {"rows": 2},
        "issue_groups": {"rows": 2},
        "table_metrics": {"rows": 1},
    },
}

engine = get_engine()

try:
    with engine.begin() as conn:
        for table in ("runs", "findings", "issue_groups", "table_metrics"):
            conn.exec_driver_sql(
                f"CREATE TEMP TABLE b34_{table} "
                f"(LIKE dq_serving.{table} INCLUDING ALL) ON COMMIT DROP"
            )

        class TempConnection:
            def execute(self, statement, params=None):
                return conn.execute(
                    text(str(statement).replace("dq_serving.", "pg_temp.b34_")),
                    params or {}
                )

        temp = TempConnection()

        check(
            verified_serving_replay(temp, manifest) is None,
            "new run needs Spark"
        )

        digest = hashlib.sha256(json.dumps(
            manifest, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False
        ).encode()).hexdigest()

        conn.execute(text("""
            INSERT INTO pg_temp.b34_runs
            (dq_run_id, source, batch_id, approval_id, attempt_id,
             publication_sha256, manifest_sha256, partial, summary, detector_counts)
            VALUES (:run, 'fixture', :run, :run, :run,
                    :sha, :sha, false, '{}', '{}')
        """), {"run": run, "sha": digest})

        for issue, group, severity, number in (
            ("1"*32, "a"*32, "ERROR", 2),
            ("2"*32, "b"*32, "WARNING", 1),
        ):
            p = {
                "run": run, "issue": issue, "group": group,
                "severity": severity, "n": number,
            }

            conn.execute(text("""
                INSERT INTO pg_temp.b34_findings
                (dq_run_id, issue_id, group_id, engine, category, issue_type,
                 rule_id, severity, scope, table_name, evidence_json, detected_at)
                VALUES (:run,:issue,:group,'RULE','TEST','TEST','RULE_TEST',
                        :severity,'ROW','person','{}',CURRENT_TIMESTAMP)
            """), p)

            conn.execute(text("""
                INSERT INTO pg_temp.b34_issue_groups
                (dq_run_id, group_id, engine, category, issue_type, rule_id,
                 severity, table_name, issue_count, person_count, sample_issue_id)
                VALUES (:run,:group,'RULE','TEST','TEST','RULE_TEST',
                        :severity,'person',:n,1,:issue)
            """), p)

        conn.execute(text("""
            INSERT INTO pg_temp.b34_table_metrics
            VALUES (:run,'person',2,1,1,50.0)
        """), {"run": run})

        check(
            verified_serving_replay(temp, manifest) == {
                "findings": 2, "issue_groups": 2, "table_metrics": 1
            },
            "verified replay"
        )

        changed = deepcopy(manifest)
        changed["extra"] = "changed"

        try:
            verified_serving_replay(temp, changed)
        except RuntimeError as exc:
            check("Immutable manifest" in str(exc), "manifest conflict rejected")
        else:
            raise RuntimeError("Manifest conflict accepted")

        calls = []

        def read(sql, params):
            calls.append(sql)
            return [dict(row) for row in temp.execute(text(sql), params).mappings()]

        filters = dict.fromkeys(
            ("engine", "severity", "table_name", "group_id", "rule_id", "scope")
        )

        with patch.object(api, "read", read):

            def findings(offset=0, limit=50, **kwargs):
                return api.findings(run, limit, offset, **{**filters, **kwargs})

            page = findings(limit=1)

            check(
                page["total"] == 2
                and [x["issue_id"] for x in page["items"]] == ["1"*32]
                and len(calls) == 1
                and "evidence_json" not in page["items"][0],
                "findings one query and response contract"
            )

            check(findings(offset=1)["items"][0]["issue_id"] == "2"*32,
                  "findings order")

            check(findings(severity="ERROR", engine="RULE")["total"] == 1,
                  "combined filters")

            check(findings(severity="UNKNOWN")["total"] == 0,
                  "no match")

            result = findings(offset=99)
            check(result["total"] == 2 and result["items"] == [],
                  "empty page retains total")

            calls.clear()
            result = api.groups(run, 1, 0)

            check(result["total"] == 2
                  and result["items"][0]["issue_count"] == 2
                  and len(calls) == 1,
                  "groups one query and order")

            check(api.groups(run, 1, 10)["items"] == [], "empty groups")

            try:
                api.findings("0"*32, 50, 0, **filters)
            except HTTPException as exc:
                check(exc.status_code == 404
                      and exc.detail["code"] == "DQ_NOT_SYNCHRONIZED",
                      "missing run contract")
            else:
                raise RuntimeError("Missing run accepted")

        conn.execute(
            text("DELETE FROM pg_temp.b34_findings WHERE issue_id=:id"),
            {"id": "1"*32}
        )

        try:
            verified_serving_replay(temp, manifest)
        except RuntimeError as exc:
            check("row count mismatch" in str(exc),
                  "replay count mismatch rejected")
        else:
            raise RuntimeError("Count mismatch accepted")

    print("PASS: B3.4 POSTGRESQL/API REGRESSION")
finally:
    engine.dispose()
