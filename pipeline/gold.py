"""
CỔNG CHẤT LƯỢNG Silver -> Gold và PHÁT HÀNH (release) lên Gold.

Quy tắc trạng thái của mỗi lần khám (visit) trong Silver:
  clean               chưa từng bị phát hiện vấn đề nào
  corrected           từng có vấn đề, kiểm tra lại bằng luật và ML không còn phát hiện lỗi
  accepted_with_flag  còn vấn đề nhưng người duyệt đã "xác nhận chấp nhận" (đề xuất acknowledged)
  blocked             còn vấn đề chưa được xử lý -> KHÔNG được lên Gold
Chỉ clean / corrected / accepted_with_flag mới được phát hành lên Gold.

Dùng trong giao diện:  from pipeline import gold
"""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from execution import executor as ex
from ml.isolation_forest import scan

ELIGIBLE = ("clean", "corrected", "accepted_with_flag")

TABLES = ["person", "visit_occurrence", "condition_occurrence", "measurement", "observation", "death"]

GATE_SQL = """
DROP TABLE IF EXISTS dq.current_issues CASCADE;
CREATE TABLE dq.current_issues AS
WITH cur AS (
    SELECT DISTINCT record_id, error_type FROM dq.findings_recheck
),
prop AS (
    SELECT DISTINCT f.record_id, f.error_type, p.status
    FROM dq.findings f JOIN proposals.proposals p ON p.group_id = f.group_id
)
SELECT DISTINCT c.record_id, c.error_type, coalesce(p.status, 'none') AS pstatus
FROM cur c LEFT JOIN prop p ON p.record_id = c.record_id AND p.error_type = c.error_type;

DROP TABLE IF EXISTS dq.visit_gate CASCADE;
CREATE TABLE dq.visit_gate AS
WITH agg AS (
    SELECT record_id, count(*) FILTER (WHERE pstatus <> 'acknowledged') AS n_unresolved
    FROM dq.current_issues GROUP BY record_id
), ever AS (SELECT DISTINCT record_id FROM dq.findings)
SELECT v.visit_occurrence_id, v.visit_source_value AS record_id, v.person_id, v.care_site_id,
       CASE WHEN a.record_id IS NULL AND e.record_id IS NULL THEN 'clean'
            WHEN a.record_id IS NULL THEN 'corrected'
            WHEN a.n_unresolved = 0 THEN 'accepted_with_flag'
            ELSE 'blocked' END AS quality_status
FROM silver.visit_occurrence v
LEFT JOIN agg a ON a.record_id = v.visit_source_value
LEFT JOIN ever e ON e.record_id = v.visit_source_value;
CREATE UNIQUE INDEX ON dq.visit_gate (visit_occurrence_id);
ANALYZE dq.visit_gate;
"""


def ensure_tables(conn):
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS gold.releases (
        release_id SERIAL PRIMARY KEY, created_at TIMESTAMP DEFAULT now(), created_by TEXT, note TEXT,
        n_visits INT, n_clean INT, n_corrected INT, n_flagged INT)""")
    for t in TABLES:
        if t == "visit_occurrence":
            cur.execute("""CREATE TABLE IF NOT EXISTS gold.visit_occurrence
                (LIKE silver.visit_occurrence INCLUDING ALL, release_id INT, quality_status TEXT)""")
        else:
            cur.execute(f"CREATE TABLE IF NOT EXISTS gold.{t} (LIKE silver.{t} INCLUDING ALL)")
    conn.commit()


def _refresh_gate(cur):
    rules = (ROOT / "rules" / "20_dq_rules.sql").read_text(encoding="utf-8")
    cur.execute(rules.replace("dq.findings", "dq.findings_recheck"))
    scan(cur, recheck=True)
    cur.execute(GATE_SQL)
    cur.execute("SELECT quality_status, count(*) FROM dq.visit_gate GROUP BY 1")
    return dict(cur.fetchall())


def assess_threshold(counts, minimum_percent):
    if not 0 <= minimum_percent <= 100:
        raise ValueError("Ngưỡng Gold phải nằm trong khoảng 0–100%.")
    total = sum(counts.values())
    eligible = sum(counts.get(status, 0) for status in ELIGIBLE)
    return {
        "percent": 100 * eligible / total if total else 0,
        "passed": total > 0 and eligible > 0 and 100 * eligible >= minimum_percent * total,
    }


def refresh_gate():
    """Chạy lại luật và ML trên cùng snapshot Silver, rồi tính trạng thái cổng."""
    conn = ex.connect()
    try:
        conn.set_session(isolation_level="REPEATABLE READ")
        with conn.cursor() as cur:
            counts = _refresh_gate(cur)
        conn.commit()
        return counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def release(reviewer, note="", *, minimum_percent=None):
    """Tái kiểm và xét ngưỡng khi có minimum_percent, rồi phát hành các lượt đủ điều kiện."""
    conn = ex.connect()
    try:
        ex.ensure_audit(conn)
        ensure_tables(conn)
        if minimum_percent is not None:
            conn.set_session(isolation_level="REPEATABLE READ")
        cur = conn.cursor()
        gate_result = {}
        if minimum_percent is not None:
            counts = _refresh_gate(cur)
            assessment = assess_threshold(counts, minimum_percent)
            gate_result = {"counts": counts, **assessment}
            if not assessment["passed"]:
                conn.commit()
                return {"release_id": None, "n_visits": 0, **gate_result}
        cur.execute("""CREATE TEMP TABLE promote ON COMMIT DROP AS
            SELECT g.visit_occurrence_id, g.quality_status FROM dq.visit_gate g
            WHERE g.quality_status IN %s
              AND NOT EXISTS (SELECT 1 FROM gold.visit_occurrence gv
                              WHERE gv.visit_occurrence_id = g.visit_occurrence_id)""", (ELIGIBLE,))
        cur.execute("SELECT count(*) FROM promote")
        n = cur.fetchone()[0]
        if n == 0:
            if minimum_percent is not None:
                conn.commit()
                return {"release_id": None, "n_visits": 0, **gate_result}
            raise ValueError("Không có lần khám mới nào đủ điều kiện để phát hành.")
        cur.execute("INSERT INTO gold.releases (created_by, note) VALUES (%s,%s) RETURNING release_id",
                    (reviewer, note))
        rid = cur.fetchone()[0]
        cur.execute("""INSERT INTO gold.visit_occurrence
            SELECT v.*, %s, p.quality_status FROM silver.visit_occurrence v
            JOIN promote p USING (visit_occurrence_id)""", (rid,))
        cur.execute("""INSERT INTO gold.person SELECT s.* FROM silver.person s
            WHERE s.person_id IN (SELECT v.person_id FROM silver.visit_occurrence v
                                  JOIN promote p USING (visit_occurrence_id))
            ON CONFLICT DO NOTHING""")
        for t in ("condition_occurrence", "measurement", "observation"):
            cur.execute(f"""INSERT INTO gold.{t} SELECT x.* FROM silver.{t} x
                JOIN promote p USING (visit_occurrence_id)""")
        cur.execute("""INSERT INTO gold.death SELECT d.* FROM silver.death d
            WHERE d.person_id IN (SELECT v.person_id FROM silver.visit_occurrence v
                                  JOIN promote p USING (visit_occurrence_id))
            ON CONFLICT DO NOTHING""")
        cur.execute("""UPDATE gold.releases SET n_visits = %s,
            n_clean = (SELECT count(*) FROM promote WHERE quality_status='clean'),
            n_corrected = (SELECT count(*) FROM promote WHERE quality_status='corrected'),
            n_flagged = (SELECT count(*) FROM promote WHERE quality_status='accepted_with_flag')
            WHERE release_id = %s""", (n, rid))
        cur.execute("""INSERT INTO audit.change_log (proposal_id, group_id, action, reviewer, status_after,
                       sql_executed, rows_affected) VALUES (NULL, NULL, 'gold_release', %s, 'released', %s, %s)""",
                    (reviewer, f"Release #{rid}: {note}", n))
        conn.commit()
        return {"release_id": rid, "n_visits": n, **gate_result}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
