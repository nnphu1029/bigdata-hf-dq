"""Generate review-only proposals for OMOP quality issue groups."""
import json

from sqlalchemy import text
from hf_omop_demo.gold import lock_demo_source, prepare_demo_revision


REVIEW_LOCK = 482621


# Templates preserve the raw source fields so reviewers can recover the correct value.
SQL_TEMPLATES = {
    "CONCEPT_ID_NEGATIVE": ("condition_occurrence", ("condition_concept_id",)),
    "DRUG_NEGATIVE_REFILLS": ("drug_exposure", ("refills",)),
    "DRUG_NEGATIVE_DAYS_SUPPLY": ("drug_exposure", ("days_supply",)),
    "DRUG_NONFINITE_QUANTITY": ("drug_exposure", ("quantity",)),
    "MEASUREMENT_NONFINITE_VALUE": ("measurement", ("value_as_number", "range_low", "range_high")),
}
NONFINITE = ("NaN", "Infinity", "-Infinity")


def build_sql_preview(rule_id, findings):
    """Build an evidence-guarded UPDATE preview from a fixed set of templates."""
    table, columns = SQL_TEMPLATES[rule_id]
    record_key = f"{table}_id"
    replacement = "0" if rule_id == "CONCEPT_ID_NEGATIVE" else "NULL"
    statements = []
    for column in columns:
        records = []
        for record_id, evidence in findings:
            try:
                record_id = int(record_id)
            except (TypeError, ValueError):
                continue
            nonfinite = evidence.get(f"{column}_text")
            value = evidence.get(column)
            if rule_id == "CONCEPT_ID_NEGATIVE":
                value = evidence.get("concept_id")
                if evidence.get("field_name") != column or type(value) is not int or value >= 0:
                    continue
                expected = str(value)
            elif column in ("refills", "days_supply") and type(value) is int and value < 0:
                expected = str(value)
            elif column not in ("refills", "days_supply") and nonfinite in NONFINITE:
                expected = f"'{nonfinite}'::double precision"
            else:
                continue
            records.append(f"    ({record_id}, {expected})")
        if records:
            values = ",\n".join(records)
            statements.append(
                f"UPDATE cdm.{table} AS target\n"
                f"SET {column} = {replacement}\n"
                f"FROM (VALUES\n{values}\n) AS fixes(record_id, old_value)\n"
                f"WHERE target.{record_key} = fixes.record_id\n"
                f"  AND target.{column} = fixes.old_value;"
            )
    return "\n\n".join(statements) or None


RECOMMENDATIONS = {
    "COMPLETENESS": "Đối chiếu hồ sơ nguồn để bổ sung trường bị thiếu.",
    "CONSISTENCY": "Đối chiếu các trường mâu thuẫn với hồ sơ nguồn trước khi chỉnh.",
    "DUPLICATE": "So sánh mã nguồn và thời điểm ghi nhận trước khi hợp nhất bản ghi.",
    "HARMONIZATION": "Kiểm tra mã và đơn vị nguồn rồi cập nhật bảng ánh xạ nếu có căn cứ.",
    "RELATIONSHIP": "Đối chiếu mã người bệnh và liên kết bản ghi với dữ liệu nguồn.",
    "STATISTICAL": "Rà soát bằng chứng bất thường cùng dữ liệu nguồn trước khi quyết định sửa.",
    "TEMPORAL": "Xác nhận các mốc ngày trong hồ sơ nguồn trước khi chỉnh.",
    "VALIDITY": "Đối chiếu giá trị bị gắn cờ và xác nhận giá trị đúng từ nguồn.",
}


def run_demo_check(engine, run_pipeline, *, report):
    """Run one demo check and make its proposals visible together."""
    with engine.begin() as conn:
        if not conn.exec_driver_sql(
            "SELECT pg_try_advisory_xact_lock(%s)", (REVIEW_LOCK,)
        ).scalar_one():
            return None
        lock_demo_source(conn)
        revision = prepare_demo_revision(conn)
        previous = conn.execute(text("""
            SELECT run_id
            FROM analytics.dq_run
            WHERE status = 'COMPLETED' AND summary_json::jsonb ->> 'demo_revision' = :revision
              AND summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
            ORDER BY started_at DESC, run_id DESC LIMIT 1
        """), {"revision": revision}).mappings().first()
        result = run_pipeline(engine, report=report)
        count = create_proposals(conn, result["run_id"], previous["run_id"] if previous else None)
        if revision is not None:
            conn.exec_driver_sql("""
                UPDATE analytics.dq_run
                SET summary_json = (summary_json::jsonb ||
                    jsonb_build_object('demo_revision', CAST(%s AS text)))::text
                WHERE run_id = %s AND status = 'COMPLETED'
            """, (revision, result["run_id"]))
    return result, count


def create_proposals(conn, run_id, previous_run_id=None):
    conn.exec_driver_sql("""
            CREATE TABLE IF NOT EXISTS analytics.cdm_proposal (
                run_id VARCHAR(36) NOT NULL,
                group_id VARCHAR(40) NOT NULL,
                recommendation TEXT NOT NULL,
                sql_preview TEXT,
                status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
                reviewer TEXT,
                reviewed_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (run_id, group_id),
                FOREIGN KEY (run_id, group_id) REFERENCES analytics.issue_group (run_id, group_id) ON DELETE CASCADE
            )
    """)
    conn.exec_driver_sql("ALTER TABLE analytics.cdm_proposal ADD COLUMN IF NOT EXISTS sql_preview TEXT")
    repair_findings = {}
    for row in conn.execute(text("""
        SELECT g.group_id, d.record_id, d.evidence_json
        FROM analytics.issue_group g
        JOIN analytics.issue_detail d ON d.run_id = g.run_id
          AND ROW(d.engine, d.category, d.issue_type, d.rule_id, d.severity, d.table_name)
              IS NOT DISTINCT FROM
              ROW(g.engine, g.category, g.issue_type, g.rule_id, g.severity, g.table_name)
        WHERE g.run_id = :run_id AND g.engine = 'CUSTOM_SQL' AND g.rule_id = ANY(:rules)
          AND (g.rule_id <> 'CONCEPT_ID_NEGATIVE' OR g.table_name = 'CONDITION_OCCURRENCE')
        ORDER BY d.record_id, d.issue_id
    """), {"run_id": run_id, "rules": list(SQL_TEMPLATES)}).mappings():
        repair_findings.setdefault(row["group_id"], []).append(
            (row["record_id"], json.loads(row["evidence_json"] or "{}"))
        )
    groups = conn.execute(text("""
        WITH findings AS (
            SELECT g.run_id, g.group_id,
                   array_agg(jsonb_build_array(d.issue_id, d.scope, d.event_timestamp)
                             ORDER BY d.issue_id) AS evidence
            FROM analytics.issue_group g
            JOIN analytics.issue_detail d ON d.run_id = g.run_id
             AND ROW(d.engine, d.category, d.issue_type, d.rule_id, d.severity, d.table_name)
                 IS NOT DISTINCT FROM
                 ROW(g.engine, g.category, g.issue_type, g.rule_id, g.severity, g.table_name)
            WHERE g.run_id IN (:run_id, :previous_run_id)
            GROUP BY g.run_id, g.group_id
        )
        SELECT g.group_id, g.engine, g.rule_id, g.category, p.recommendation AS previous_recommendation,
               p.sql_preview AS previous_sql_preview, p.status, p.reviewer, p.reviewed_at
        FROM analytics.issue_group g
        LEFT JOIN findings current ON current.run_id = g.run_id AND current.group_id = g.group_id
        LEFT JOIN findings previous ON previous.run_id = :previous_run_id
            AND previous.group_id = g.group_id AND previous.evidence = current.evidence
        LEFT JOIN analytics.cdm_proposal p ON p.run_id = previous.run_id AND p.group_id = previous.group_id
        WHERE g.run_id = :run_id
    """), {"run_id": run_id, "previous_run_id": previous_run_id}).mappings()
    proposals = []
    for group in groups:
        recommendation = (
            "Kiểm tra thay đổi nguồn và quy trình ghi nhận giữa hai kỳ."
            if group["engine"] == "PSI"
            else RECOMMENDATIONS.get(group["category"], "Đối chiếu bằng chứng với dữ liệu nguồn.")
        )
        findings = repair_findings.get(group["group_id"])
        sql_preview = build_sql_preview(group["rule_id"], findings) if findings else None
        if sql_preview and group["rule_id"] == "CONCEPT_ID_NEGATIVE":
            recommendation = (
                "Đề xuất đặt mã chẩn đoán OMOP âm về 0 (chưa ánh xạ). "
                "Giữ nguyên mã nguồn để rà soát và ánh xạ lại."
            )
        elif sql_preview:
            recommendation = (
                "Đề xuất đặt trường tùy chọn có giá trị không hợp lệ về NULL. "
                "Đối chiếu hồ sơ nguồn trước khi bổ sung giá trị đúng."
            )
        unchanged = (
            recommendation == group["previous_recommendation"]
            and sql_preview == group["previous_sql_preview"]
        )
        proposals.append({
            "run_id": run_id, "group_id": group["group_id"], "recommendation": recommendation,
            "sql_preview": sql_preview,
            "status": group["status"] if unchanged else "pending",
            "reviewer": group["reviewer"] if unchanged else None,
            "reviewed_at": group["reviewed_at"] if unchanged else None,
        })
    if proposals:
        conn.execute(text("""
            INSERT INTO analytics.cdm_proposal
                (run_id, group_id, recommendation, sql_preview, status, reviewer, reviewed_at)
            VALUES (:run_id, :group_id, :recommendation, :sql_preview, :status, :reviewer, :reviewed_at)
            ON CONFLICT (run_id, group_id) DO NOTHING
        """), proposals)
    return len(proposals)


def review_proposal(engine, run_id, group_id, reviewer, decision):
    if decision not in {"approved", "rejected"} or not reviewer.strip():
        raise ValueError("Cần tên người duyệt và quyết định hợp lệ.")
    with engine.begin() as conn:
        conn.exec_driver_sql("SELECT pg_advisory_xact_lock(%s)", (REVIEW_LOCK,))
        result = conn.execute(text("""
            UPDATE analytics.cdm_proposal
            SET status = :decision, reviewer = :reviewer, reviewed_at = NOW()
            WHERE run_id = :run_id AND group_id = :group_id AND status = 'pending'
              AND EXISTS (
                  SELECT 1 FROM (
                      SELECT d.run_id FROM analytics.dq_run d
                      JOIN analytics.bronze_demo_load l
                        ON (d.summary_json::jsonb ->> 'demo_revision') = (to_jsonb(l) ->> 'revision')
                      WHERE d.status = 'COMPLETED'
                        AND d.summary_json::jsonb ->> 'purpose' IS DISTINCT FROM 'measurement'
                      ORDER BY d.started_at DESC, d.run_id DESC LIMIT 1
                  ) r
                  WHERE r.run_id = :run_id
              )
        """), {"run_id": run_id, "group_id": group_id, "decision": decision, "reviewer": reviewer.strip()})
        return result.rowcount == 1
