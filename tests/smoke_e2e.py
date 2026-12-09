"""
BÀI KIỂM TRA END-TO-END trên DATABASE TEST RIÊNG (hfregistry_test), không đụng dữ liệu thật.
Cần Postgres đang chạy và user có quyền CREATE DATABASE (user mặc định của docker-compose có).

Chạy:  python tests/smoke_e2e.py            # tự tạo DB test, chạy xong tự xóa
       python tests/smoke_e2e.py --keep     # giữ lại DB test để xem bằng psql

Kiểm tra:
  1. Chu trình sinh -> gửi Bronze -> reset -> 7 bước pipeline -> cổng chất lượng -> phát hành Gold chạy được.
  2. Cùng seed cho cùng kết quả (số phát hiện, trạng thái cổng, số lần khám lên Gold).
  3. Chạy lại với seed khác: Gold chỉ chứa dữ liệu của lần chạy mới (không còn Gold cũ).
  4. Chất lượng phát hiện không tụt dưới ngưỡng (Precision/Recall).
  5. Các rào chắn: audit append-only, executor chỉ cho UPDATE/DELETE trên silver.
"""
import argparse, os, pathlib, sys, tempfile
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
TEST_DB = "hfregistry_test"
os.environ["POSTGRES_DB"] = TEST_DB      # đặt trước khi import: các script con kế thừa biến này
import psycopg2
from dotenv import load_dotenv
load_dotenv()                            # mặc định không ghi đè biến đã đặt ở trên

from generator import generate as gen
from loader import load_bronze as lb
from execution import executor as ex
from pipeline import demo, gold

N = 2000
MIN_RECALL, MIN_PRECISION = 0.95, 0.90
PERFECT_RECALL = ["missing", "duplicate", "temporal", "unit", "range"]   # luật tất định phải bắt đủ


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def cfg(db):
    return dict(host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
                user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
                dbname=db)


def create_test_db():
    c = psycopg2.connect(**cfg("postgres")); c.autocommit = True
    cur = c.cursor()
    cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    cur.execute(f"CREATE DATABASE {TEST_DB}")
    c.close()
    c = psycopg2.connect(**cfg(TEST_DB)); c.autocommit = True
    c.cursor().execute((ROOT / "src" / "sql" / "init.sql").read_text(encoding="utf-8"))
    c.close()


def drop_test_db():
    c = psycopg2.connect(**cfg("postgres")); c.autocommit = True
    c.cursor().execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    c.close()


def rows(sql, params=None):
    conn = ex.connect()
    try:
        cur = conn.cursor(); cur.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


def scalar(sql, params=None):
    return rows(sql, params)[0][0]


def cycle(seed, tmp):
    """Một chu trình đầy đủ như người dùng bấm trên giao diện. Trả về các con số để so sánh."""
    files, truth, clean, dup = gen.build_dataset(N, seed)
    gen.write_dataset(files, truth, clean, tmp)
    counts = lb.load_all(tmp)
    check(counts["bronze.hospital_a"] + counts["bronze.hospital_b"] + counts["bronze.hospital_c"]
          == sum(len(v) for v in files.values()), "số dòng Bronze không khớp số dòng đã sinh")
    check(counts["eval.ground_truth"] == len(truth), "số dòng ground_truth không khớp")

    demo.reset_downstream("smoke")
    check(scalar("SELECT count(*) FROM information_schema.tables WHERE table_schema IN "
                 "('silver','dq','proposals','gold')") == 0, "reset chưa xóa sạch các tầng sau Bronze")
    for key in demo.STEP_KEYS:
        r = demo.run_step(key)
        check(r["ok"], f"bước '{key}' lỗi:\n{r['output'][-800:]}")

    # chất lượng phát hiện
    pr = {et: (float(p), float(rc)) for et, p, rc in rows(
        "SELECT error_type, precision, recall FROM eval.detection_results WHERE run_label = 'demo'")}
    check("ALL" in pr, "không có kết quả đánh giá tổng")
    p_all, r_all = pr["ALL"]
    check(r_all >= MIN_RECALL, f"Recall tổng {r_all:.3f} < {MIN_RECALL}")
    check(p_all >= MIN_PRECISION, f"Precision tổng {p_all:.3f} < {MIN_PRECISION}")
    for et in PERFECT_RECALL:
        check(pr.get(et, (0, 0))[1] == 1.0, f"Recall lỗi '{et}' phải là 100%, đang là {pr.get(et)}")

    n_auto = scalar("SELECT count(*) FROM proposals.proposals WHERE status = 'auto_applied'")
    check(n_auto >= 1, "không có đề xuất nào được tự áp dụng")

    gate = gold.refresh_gate()
    check(gate.get("corrected", 0) > 0, f"không có lần khám 'corrected' sau khi tự sửa: {gate}")
    check(gate.get("blocked", 0) > 0, f"không có lần khám 'blocked' (lỗi chưa duyệt): {gate}")
    eligible = sum(gate.get(s, 0) for s in gold.ELIGIBLE)
    rel = gold.release("smoke", f"seed {seed}")
    check(rel["n_visits"] == eligible, f"phát hành {rel['n_visits']} nhưng đủ điều kiện {eligible}")
    return dict(findings=scalar("SELECT count(*) FROM dq.findings"),
                groups=scalar("SELECT count(*) FROM dq.error_groups"),
                gate=dict(sorted(gate.items())), released=rel["n_visits"],
                gold_visits=scalar("SELECT count(*) FROM gold.visit_occurrence"),
                recall=round(r_all, 4), precision=round(p_all, 4))


def test_ml_recheck():
    visit_id, record_id = rows(
        "SELECT visit_occurrence_id, record_id FROM dq.visit_gate "
        "WHERE quality_status = 'clean' ORDER BY visit_occurrence_id LIMIT 1"
    )[0]
    before = rows("SELECT finding_id, group_id FROM dq.findings ORDER BY finding_id")
    with ex.connect() as conn, conn.cursor() as cur:
        cur.execute("UPDATE silver.observation SET value_as_number = NULL WHERE visit_occurrence_id = %s",
                    (visit_id,))
        check(cur.rowcount > 0, "Lượt khám kiểm thử thiếu observation")

    gold.refresh_gate()
    result = rows(
        "SELECT g.quality_status, i.pstatus FROM dq.visit_gate g "
        "JOIN dq.current_issues i USING (record_id) "
        "WHERE g.record_id = %s AND i.error_type = 'ml_not_scored'", (record_id,)
    )
    check(result == [("blocked", "none")], f"Re-check bỏ sót lượt khám thiếu đầu vào ML: {result}")
    check(scalar("SELECT count(*) FROM dq.findings_recheck WHERE rule_id = 'ML_IFOREST'") > 0,
          "Re-check không ghi phát hiện Isolation Forest")
    check(rows("SELECT finding_id, group_id FROM dq.findings ORDER BY finding_id") == before,
          "Re-check làm thay đổi phát hiện dùng cho đề xuất ban đầu")


def test_guards():
    try:
        rows("DELETE FROM audit.change_log")
        check(False, "audit.change_log cho phép xóa (phải append-only)")
    except psycopg2.Error:
        pass
    for bad in ["DROP TABLE silver.person", "UPDATE gold.person SET person_id = 1",
                "DELETE FROM silver.person; DROP TABLE silver.visit_occurrence",
                "UPDATE silver.person SET person_id = 1 FROM audit.change_log"]:
        try:
            ex.validate_sql(bad)
            check(False, f"executor không chặn câu lệnh: {bad}")
        except ValueError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="không xóa DB test khi xong")
    args = ap.parse_args()
    create_test_db()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            a = cycle(42, tmp); print("chu trình 1 (seed 42):", a, flush=True)
            n_log = scalar("SELECT count(*) FROM audit.change_log")
            b = cycle(42, tmp); print("chu trình 2 (seed 42):", b, flush=True)
            check(a == b, f"cùng seed nhưng kết quả khác nhau:\n  {a}\n  {b}")
            c = cycle(7, tmp); print("chu trình 3 (seed 7): ", c, flush=True)
            check(c["gold_visits"] == c["released"],
                  f"Gold có {c['gold_visits']} lần khám nhưng lần phát hành mới chỉ {c['released']}: còn dữ liệu Gold cũ")
            check(scalar("SELECT count(*) FROM audit.change_log") > n_log, "audit không tích lũy qua các chu trình")
            check(scalar("SELECT count(*) FROM audit.change_log WHERE action = 'demo_reset'") == 3,
                  "mỗi lần reset phải ghi đúng một dòng demo_reset")
        test_ml_recheck()
        test_guards()
        print("\nPASS: tất cả kiểm tra đều đạt.")
    except AssertionError as e:
        print("\nFAIL:", e)
        sys.exit(1)
    finally:
        if args.keep:
            print(f"Giữ lại database {TEST_DB}.")
        else:
            drop_test_db()


if __name__ == "__main__":
    main()
