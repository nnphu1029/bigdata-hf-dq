"""
BƯỚC 9: đo chất lượng SỬA LỖI sau khi các đề xuất đã được áp dụng.

 - Độ chính xác sửa lỗi: trong các bản ghi đã bị sửa, bao nhiêu % đúng với giá trị gốc (eval.clean_truth)
 - Độ phủ sửa lỗi     : trong các lỗi thật, bao nhiêu % đã được sửa đúng
 - Hồi quy            : số bản ghi đang ĐÚNG mà bị làm hỏng (phải bằng 0)
 - Re-check           : chạy lại các luật trên Silver sau sửa, so số lỗi trước/sau

Chạy:  python src/evaluation/evaluate_corrections.py --label after_fix_100k
"""
import argparse, os, pathlib
import psycopg2
from dotenv import load_dotenv
load_dotenv()

ROOT = pathlib.Path(__file__).resolve().parents[1]

def correct_sql(t, tol):
    if t == "unit":
        return f"""SELECT v.visit_source_value AS record_id
            FROM silver.visit_occurrence v
            JOIN silver.measurement m ON m.visit_occurrence_id = v.visit_occurrence_id
                                     AND m.measurement_key = 'creatinine'
            JOIN eval.clean_truth c ON c.record_id = v.visit_source_value
            WHERE abs(m.value_as_number - c.creatinine::numeric) <= {tol}"""
    if t == "coding":
        return """SELECT v.visit_source_value AS record_id
            FROM silver.visit_occurrence v
            JOIN silver.condition_occurrence co ON co.visit_occurrence_id = v.visit_occurrence_id
            JOIN eval.clean_truth c ON c.record_id = v.visit_source_value
            WHERE co.condition_source_value = c.icd10"""
    if t == "duplicate":
        return """SELECT g.record_id FROM eval.ground_truth g
            WHERE g.error_type = 'duplicate'
              AND NOT EXISTS (SELECT 1 FROM silver.visit_occurrence v WHERE v.visit_source_value = g.record_id)"""

def counts(cur, t, tol):
    cur.execute(f"""
    WITH gt AS (SELECT DISTINCT record_id FROM eval.ground_truth WHERE error_type = %(t)s),
         corr AS ({correct_sql(t, tol)}),
         applied AS (SELECT DISTINCT f.record_id FROM dq.findings f
                     JOIN proposals.proposals p ON p.group_id = f.group_id
                     WHERE f.error_type = %(t)s AND f.detected_by = 'rule'
                       AND p.status IN ('approved','edited','auto_applied')
                       AND p.fix_template <> 'FLAG_FOR_REVIEW')
    SELECT (SELECT count(*) FROM gt),
           (SELECT count(*) FROM gt JOIN corr USING (record_id)),
           (SELECT count(*) FROM applied),
           (SELECT count(*) FROM applied JOIN corr USING (record_id))""", {"t": t})
    return cur.fetchone()

def regression(cur, tol):
    cur.execute(f"""SELECT count(*) FROM silver.visit_occurrence v
        JOIN silver.measurement m ON m.visit_occurrence_id = v.visit_occurrence_id AND m.measurement_key = 'creatinine'
        JOIN eval.clean_truth c ON c.record_id = v.visit_source_value
        WHERE abs(m.value_as_number - c.creatinine::numeric) > {tol}
          AND NOT EXISTS (SELECT 1 FROM eval.ground_truth g WHERE g.record_id = v.visit_source_value AND g.error_type = 'unit')""")
    a = cur.fetchone()[0]
    cur.execute("""SELECT count(*) FROM silver.visit_occurrence v
        JOIN silver.condition_occurrence co ON co.visit_occurrence_id = v.visit_occurrence_id
        JOIN eval.clean_truth c ON c.record_id = v.visit_source_value
        WHERE co.condition_source_value <> c.icd10
          AND NOT EXISTS (SELECT 1 FROM eval.ground_truth g WHERE g.record_id = v.visit_source_value AND g.error_type = 'coding')""")
    b = cur.fetchone()[0]
    return a, b

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="after_fix")
    ap.add_argument("--tol", type=float, default=0.06, help="sai số cho phép của creatinine (mg/dL)")
    args = ap.parse_args()
    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS eval.correction_results (
        run_label TEXT, error_type TEXT, n_errors INT, n_fixed_correct INT, n_applied INT,
        n_applied_correct INT, accuracy NUMERIC, coverage NUMERIC, created_at TIMESTAMP DEFAULT now())""")
    cur.execute("DELETE FROM eval.correction_results WHERE run_label = %s", (args.label,))

    print("\n=== ĐỘ CHÍNH XÁC VÀ ĐỘ PHỦ SỬA LỖI ===")
    print(f"{'Loại lỗi':<11}{'Lỗi thật':>9}{'Sửa đúng':>10}{'Độ phủ':>9}{'Đã áp dụng':>12}{'Áp dụng đúng':>14}{'Độ chính xác':>14}")
    print("-" * 79)
    T = [0, 0, 0, 0]
    for t in ["unit", "duplicate", "coding"]:
        n_gt, n_fix, n_app, n_app_ok = counts(cur, t, args.tol)
        cov = n_fix / n_gt if n_gt else 0
        acc = n_app_ok / n_app if n_app else 0
        T = [a + b for a, b in zip(T, (n_gt, n_fix, n_app, n_app_ok))]
        print(f"{t:<11}{n_gt:>9}{n_fix:>10}{cov:>9.1%}{n_app:>12}{n_app_ok:>14}{acc:>14.1%}")
        cur.execute("INSERT INTO eval.correction_results VALUES (%s,%s,%s,%s,%s,%s,%s,%s,now())",
                    (args.label, t, n_gt, n_fix, n_app, n_app_ok, round(acc, 4), round(cov, 4)))
    acc = T[3] / T[2] if T[2] else 0
    cov = T[1] / T[0] if T[0] else 0
    print("-" * 79)
    print(f"{'TỔNG':<11}{T[0]:>9}{T[1]:>10}{cov:>9.1%}{T[2]:>12}{T[3]:>14}{acc:>14.1%}")
    cur.execute("INSERT INTO eval.correction_results VALUES (%s,'ALL',%s,%s,%s,%s,%s,%s,now())",
                (args.label, T[0], T[1], T[2], T[3], round(acc, 4), round(cov, 4)))
    print("(Chỉ tính 3 loại lỗi sửa được tự động; missing, range, temporal, outlier chuyển người duyệt.)")

    ra, rb = regression(cur, args.tol)
    print(f"\n=== HỒI QUY (bản ghi đúng bị làm hỏng; mong đợi 0) ===")
    print(f"creatinine: {ra}   |   mã ICD: {rb}")

    # Re-check: chạy lại các luật vào bảng dq.findings_recheck (không đụng dq.findings)
    sql = (ROOT / "rules" / "20_dq_rules.sql").read_text(encoding="utf-8").replace("dq.findings", "dq.findings_recheck")
    cur.execute(sql)
    cur.execute("""
        WITH b AS (SELECT DISTINCT record_id, error_type FROM dq.findings WHERE detected_by = 'rule'),
             a AS (SELECT DISTINCT record_id, error_type FROM dq.findings_recheck)
        SELECT t.error_type,
               (SELECT count(*) FROM b WHERE b.error_type = t.error_type),
               (SELECT count(*) FROM a WHERE a.error_type = t.error_type)
        FROM (SELECT error_type FROM b UNION SELECT error_type FROM a) t ORDER BY 1""")
    rows = cur.fetchall()
    print("\n=== RE-CHECK: số lỗi do luật phát hiện, trước và sau sửa ===")
    print(f"{'Loại lỗi':<11}{'Trước':>8}{'Sau':>8}{'Giảm':>9}")
    print("-" * 36)
    tb = ta = 0
    for et, b, a in rows:
        tb, ta = tb + b, ta + a
        print(f"{et:<11}{b:>8}{a:>8}{(b - a) / b if b else 0:>9.1%}")
    print("-" * 36)
    print(f"{'TỔNG':<11}{tb:>8}{ta:>8}{(tb - ta) / tb if tb else 0:>9.1%}")

    cur.execute("SELECT status, count(*), coalesce(sum(affected_rows),0) FROM proposals.proposals GROUP BY 1 ORDER BY 1")
    print("\n=== TRẠNG THÁI ĐỀ XUẤT ===")
    for s, n, r in cur.fetchall():
        print(f"{s:<14}{n:>5} đề xuất  {r:>7} phát hiện")
    conn.commit(); conn.close()
    print(f"\nĐã lưu vào eval.correction_results (run_label = '{args.label}')")

if __name__ == "__main__":
    main()