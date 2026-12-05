"""
Tính Precision / Recall của phát hiện lỗi, so dq.findings với eval.ground_truth.
Một "phát hiện đúng" = trùng cả record_id lẫn error_type.

Chạy:  python evaluation/evaluate.py --label rules_100k
"""
import argparse, os
import psycopg2
from dotenv import load_dotenv
load_dotenv()

SQL = """
WITH gt AS (SELECT DISTINCT record_id, error_type FROM eval.ground_truth),
     f  AS (SELECT DISTINCT record_id, error_type FROM dq.findings),
types AS (SELECT error_type FROM gt UNION SELECT error_type FROM f),
tp AS (SELECT gt.error_type, count(*) n FROM gt JOIN f USING (record_id, error_type) GROUP BY 1),
fp AS (SELECT f.error_type, count(*) n FROM f LEFT JOIN gt USING (record_id, error_type)
       WHERE gt.record_id IS NULL GROUP BY 1),
fn AS (SELECT gt.error_type, count(*) n FROM gt LEFT JOIN f USING (record_id, error_type)
       WHERE f.record_id IS NULL GROUP BY 1)
SELECT t.error_type,
       coalesce(tp.n,0), coalesce(fp.n,0), coalesce(fn.n,0)
FROM types t
LEFT JOIN tp USING (error_type) LEFT JOIN fp USING (error_type) LEFT JOIN fn USING (error_type)
ORDER BY 1
"""

def pr(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return p, r

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="run")
    args = ap.parse_args()
    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS eval.detection_results (
        run_label TEXT, error_type TEXT, tp INT, fp INT, fn INT,
        precision NUMERIC, recall NUMERIC, created_at TIMESTAMP DEFAULT now())""")
    cur.execute("DELETE FROM eval.detection_results WHERE run_label = %s", (args.label,))
    cur.execute(SQL)
    rows = cur.fetchall()
    print(f"\n{'Loại lỗi':<12}{'TP':>8}{'FP':>8}{'FN':>8}{'Precision':>12}{'Recall':>10}")
    print("-" * 58)
    TP = FP = FN = 0
    for et, tp, fp, fn in rows:
        p, r = pr(tp, fp, fn)
        TP, FP, FN = TP + tp, FP + fp, FN + fn
        print(f"{et:<12}{tp:>8}{fp:>8}{fn:>8}{p:>11.1%}{r:>10.1%}")
        cur.execute("INSERT INTO eval.detection_results (run_label,error_type,tp,fp,fn,precision,recall)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s)", (args.label, et, tp, fp, fn, round(p, 4), round(r, 4)))
    p, r = pr(TP, FP, FN)
    print("-" * 58)
    print(f"{'TỔNG':<12}{TP:>8}{FP:>8}{FN:>8}{p:>11.1%}{r:>10.1%}")
    cur.execute("INSERT INTO eval.detection_results (run_label,error_type,tp,fp,fn,precision,recall)"
                " VALUES (%s,'ALL',%s,%s,%s,%s,%s)", (args.label, TP, FP, FN, round(p, 4), round(r, 4)))
    conn.commit(); conn.close()
    print(f"\nĐã lưu kết quả vào eval.detection_results (run_label = '{args.label}')")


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