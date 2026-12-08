"""
HỆ THỐNG THỰC THI (execution sub-system): nhận quyết định duyệt, kiểm tra an toàn,
sửa Silver, ghi nhật ký append-only vào audit.change_log.

CLI:  python src/execution/executor.py --auto      # áp dụng các đề xuất tự động (needs_human = false)
"""
import argparse, os, re
import psycopg2
from dotenv import load_dotenv
load_dotenv()

AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS audit.change_log (
    log_id        BIGSERIAL PRIMARY KEY,
    proposal_id   INT,
    group_id      INT,
    action        TEXT,
    reviewer      TEXT,
    status_after  TEXT,
    sql_executed  TEXT,
    rows_affected INT,
    executed_at   TIMESTAMP DEFAULT now()
);
CREATE OR REPLACE FUNCTION audit.no_modify() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'audit.change_log là append-only: không được sửa hoặc xóa'; END;
$$ LANGUAGE plpgsql;
CREATE OR REPLACE TRIGGER change_log_append_only
    BEFORE UPDATE OR DELETE ON audit.change_log
    FOR EACH ROW EXECUTE FUNCTION audit.no_modify();
"""

# Rào chắn an toàn: chỉ cho UPDATE / DELETE FROM trên schema silver
ALLOWED = re.compile(r"^\s*(UPDATE\s+silver\.\w+|DELETE\s+FROM\s+silver\.\w+)", re.I)
FORBIDDEN = re.compile(r"\b(DROP|TRUNCATE|ALTER|GRANT|REVOKE|COPY|CREATE|INSERT)\b"
                       r"|\b(audit|eval|bronze|gold|proposals)\.", re.I)
DONE = ("approved", "edited", "auto_applied", "rejected", "acknowledged")


def connect():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))


def validate_sql(sql):
    stmts = [s.strip() for s in (sql or "").split(";") if s.strip()]
    if not stmts:
        raise ValueError("SQL rỗng")
    for s in stmts:
        if not ALLOWED.match(s):
            raise ValueError("Chỉ cho phép UPDATE hoặc DELETE FROM trên schema silver: " + s[:60])
        if FORBIDDEN.search(s):
            raise ValueError("Câu lệnh chứa từ khóa hoặc schema bị cấm: " + s[:60])
    return stmts


def ensure_audit(conn):
    with conn.cursor() as cur:
        cur.execute(AUDIT_DDL)
    conn.commit()


def dry_run(proposal_id, sql=None):
    """Chạy thử trong giao dịch rồi rollback; trả về số dòng bị ảnh hưởng (của câu lệnh cuối)."""
    conn = connect()
    try:
        cur = conn.cursor()
        if sql is None:
            cur.execute("SELECT sql_preview FROM proposals.proposals WHERE proposal_id = %s", (proposal_id,))
            sql = cur.fetchone()[0]
        validate_sql(sql)
        cur.execute(sql)
        n = cur.rowcount
        conn.rollback()
        return n
    finally:
        conn.close()


def _apply(conn, pid, reviewer, action, edited_sql=None):
    cur = conn.cursor()
    cur.execute("SELECT status, sql_preview, group_id FROM proposals.proposals "
                "WHERE proposal_id = %s FOR UPDATE", (pid,))
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"Không có đề xuất {pid}")
    status, preview, gid = row
    if status in DONE:
        raise ValueError(f"Đề xuất {pid} đã được xử lý ({status})")

    sql, rows = None, 0
    if action == "reject":
        new_status = "rejected"
    elif action == "auto":
        sql, new_status = preview, "auto_applied"
    elif action == "approve":
        edited = bool(edited_sql and edited_sql.strip() and edited_sql.strip() != (preview or "").strip())
        sql = edited_sql if edited else preview
        new_status = "edited" if edited else "approved"
        if not (sql or "").strip():
            sql, new_status = None, "acknowledged"   # đề xuất chỉ cảnh báo, không có SQL
    else:
        raise ValueError("action không hợp lệ")

    if sql:
        validate_sql(sql)
        cur.execute(sql)
        rows = cur.rowcount
    cur.execute("UPDATE proposals.proposals SET status=%s, reviewer=%s, reviewed_at=now() "
                "WHERE proposal_id=%s", (new_status, reviewer, pid))
    cur.execute("INSERT INTO audit.change_log (proposal_id, group_id, action, reviewer, status_after, "
                "sql_executed, rows_affected) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (pid, gid, action, reviewer, new_status, sql, rows))
    return {"proposal_id": pid, "status": new_status, "rows_affected": rows}


def apply(proposal_id, reviewer, action, edited_sql=None):
    conn = connect()
    try:
        ensure_audit(conn)
        res = _apply(conn, proposal_id, reviewer, action, edited_sql)
        conn.commit()
        return res
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def apply_auto():
    conn = connect()
    ensure_audit(conn)
    cur = conn.cursor()
    cur.execute("SELECT proposal_id FROM proposals.proposals "
                "WHERE needs_human = false AND status = 'auto_pending' ORDER BY proposal_id")
    ids = [r[0] for r in cur.fetchall()]
    out = []
    for pid in ids:
        try:
            out.append(_apply(conn, pid, "system:auto", "auto"))
            conn.commit()
        except Exception as e:
            conn.rollback()
            out.append({"proposal_id": pid, "error": str(e)})
    conn.close()
    return out

def approve_suggested(reviewer="sim:reviewer"):
    """MÔ PHỎNG người duyệt chấp nhận mọi đề xuất có mẫu sửa (dùng để đo benchmark)."""
    conn = connect()
    ensure_audit(conn)
    cur = conn.cursor()
    cur.execute("SELECT proposal_id FROM proposals.proposals "
                "WHERE status = 'pending' AND fix_template <> 'FLAG_FOR_REVIEW' ORDER BY proposal_id")
    ids = [r[0] for r in cur.fetchall()]
    out = []
    for pid in ids:
        try:
            out.append(_apply(conn, pid, reviewer, "approve"))
            conn.commit()
        except Exception as e:
            conn.rollback()
            out.append({"proposal_id": pid, "error": str(e)})
    conn.close()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--approve-suggested", action="store_true",
                    help="mô phỏng người duyệt chấp nhận mọi đề xuất có mẫu sửa")
    a = ap.parse_args()
    if a.auto:
        for r in apply_auto():
            print(r)
    if a.approve_suggested:
        for r in approve_suggested():
            print(r)