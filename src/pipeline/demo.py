"""
THAO TÁC PHỤC VỤ DEMO (dùng chung cho giao diện và bài test):
  - run_step(): chạy một bước của pipeline (đúng các script CLI hiện có, không đổi logic)
  - reset_downstream(): xóa các tầng phía sau Bronze để chạy lại từ đầu
  - layer_counts(): số dòng hiện có ở từng tầng

Reset giữ nguyên bronze, eval và audit. audit.change_log là append-only theo thiết kế,
nên reset chỉ ghi thêm một dòng mốc 'demo_reset' để phân tách các lần chạy.
"""
import os, pathlib, subprocess, sys, time
SOURCE_ROOT = pathlib.Path(__file__).resolve().parents[1]
ROOT = SOURCE_ROOT.parent
sys.path.insert(0, str(SOURCE_ROOT))
from execution import executor as ex

PY = sys.executable

# (mã bước, tên hiển thị, lệnh). Thứ tự là thứ tự phụ thuộc, không đảo được.
STEPS = [
    ("silver", "Chuẩn hóa sang OMOP (Silver)",           [PY, "src/loader/run_sql.py", "src/sql/10_silver_omop.sql"]),
    ("rules",  "Phát hiện lỗi bằng luật",                [PY, "src/loader/run_sql.py", "src/rules/20_dq_rules.sql"]),
    ("ml",     "Phát hiện ngoại lệ (Isolation Forest)",  [PY, "src/ml/isolation_forest.py", "--contamination", "0.012"]),
    ("group",  "Gom nhóm lỗi",                           [PY, "src/loader/run_sql.py", "src/sql/30_error_groups.sql"]),
    ("agent",  "Agent đề xuất sửa",                      [PY, "src/agent/agent_stub.py"]),
    ("auto",   "Tự áp dụng các đề xuất an toàn",         [PY, "src/execution/executor.py", "--auto"]),
    ("eval",   "Đánh giá phát hiện (Precision/Recall)",  [PY, "src/evaluation/evaluate.py", "--label", "demo"]),
]
STEP_KEYS = [s[0] for s in STEPS]

# schema bị xóa khi reset (vocab do bước Silver tự tạo lại)
DROP_SCHEMAS = ["silver", "dq", "proposals", "gold", "vocab"]
RECREATE_SCHEMAS = ["silver", "dq", "proposals", "gold"]

COUNT_TABLES = [
    ("Bronze · bệnh viện A", "bronze.hospital_a"), ("Bronze · bệnh viện B", "bronze.hospital_b"),
    ("Bronze · bệnh viện C", "bronze.hospital_c"), ("Silver · lần khám", "silver.visit_occurrence"),
    ("Phát hiện lỗi", "dq.findings"), ("Nhóm lỗi", "dq.error_groups"),
    ("Đề xuất của Agent", "proposals.proposals"), ("Gold · lần khám", "gold.visit_occurrence"),
]


def run_step(key):
    """Chạy một bước trong thư mục gốc của repo. Trả về dict(ok, seconds, output)."""
    cmd = next(c for k, _, c in STEPS if k == key)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    t0 = time.perf_counter()
    r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return dict(ok=r.returncode == 0, seconds=time.perf_counter() - t0,
                output=(r.stdout + ("\n" + r.stderr if r.stderr.strip() else "")).strip())


def reset_downstream(reviewer="demo"):
    """Xóa Silver, dq, proposals, Gold (và vocab) để chạy lại từ Bronze.
    Cần thiết vì Gold giữ visit_occurrence_id cũ, mà Silver đánh số lại từ đầu mỗi lần chạy."""
    conn = ex.connect()
    try:
        ex.ensure_audit(conn)
        cur = conn.cursor()
        for s in DROP_SCHEMAS:
            cur.execute(f"DROP SCHEMA IF EXISTS {s} CASCADE")
        for s in RECREATE_SCHEMAS:
            cur.execute(f"CREATE SCHEMA {s}")
        cur.execute("INSERT INTO audit.change_log (proposal_id, group_id, action, reviewer, status_after, "
                    "sql_executed, rows_affected) VALUES (NULL, NULL, 'demo_reset', %s, 'reset', %s, NULL)",
                    (reviewer, "DROP SCHEMA " + ", ".join(DROP_SCHEMAS) + " CASCADE; CREATE SCHEMA " +
                     ", ".join(RECREATE_SCHEMAS)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def layer_counts():
    """[(nhãn, số dòng hoặc None nếu bảng chưa có)]. Ném lỗi nếu không kết nối được CSDL."""
    conn = ex.connect()
    out = []
    try:
        cur = conn.cursor()
        for label, table in COUNT_TABLES:
            try:
                cur.execute(f"SELECT count(*) FROM {table}")
                out.append((label, cur.fetchone()[0]))
            except Exception:
                conn.rollback()
                out.append((label, None))
    finally:
        conn.close()
    return out
