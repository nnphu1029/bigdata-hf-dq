"""
BƯỚC 6: Isolation Forest phát hiện ngoại lệ đa chiều trên các bản ghi
ĐÃ QUA bộ lọc luật (không bị luật nào gắn cờ).

Chạy:
  python src/ml/isolation_forest.py --contamination 0.012
  python src/evaluation/evaluate.py --label ml_100k
"""
import argparse, os, time
import numpy as np
import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from psycopg2 import sql
from sklearn.ensemble import IsolationForest
from dotenv import load_dotenv
load_dotenv()

QUERY = sql.SQL("""
SELECT v.visit_source_value AS record_id, v.person_id,
       max(m.value_as_number) FILTER (WHERE m.measurement_key = 'lvef')       AS lvef,
       max(m.value_as_number) FILTER (WHERE m.measurement_key = 'nt_probnp')  AS nt_probnp,
       o.value_as_number AS nyha
FROM silver.visit_occurrence v
LEFT JOIN silver.measurement m ON m.visit_occurrence_id = v.visit_occurrence_id
LEFT JOIN silver.observation o ON o.visit_occurrence_id = v.visit_occurrence_id
WHERE NOT EXISTS (SELECT 1 FROM {} f
                  WHERE f.record_id = v.visit_source_value AND f.detected_by = 'rule')
GROUP BY v.visit_source_value, v.person_id, o.value_as_number
""")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contamination", type=float, default=0.012,
                    help="tỷ lệ bản ghi dự kiến bất thường (quyết định ngưỡng gắn cờ)")
    ap.add_argument("--trees", type=int, default=200)
    ap.add_argument("--max-fit", type=int, default=200_000,
                    help="huấn luyện trên mẫu tối đa N dòng, rồi chấm điểm toàn bộ")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))
    try:
        with conn, conn.cursor() as cur:
            scan(cur, **vars(args))
    finally:
        conn.close()


def scan(cur, *, recheck=False, contamination=0.012, trees=200, max_fit=200_000, seed=42):
    """Chấm điểm lượt khám đã qua luật trong giao dịch của bên gọi."""
    table = "findings_recheck" if recheck else "findings"
    findings = sql.Identifier("dq", table)
    t0 = time.time()
    cur.execute(QUERY.format(findings))
    df = pd.DataFrame(cur.fetchall(), columns=["record_id", "person_id", "lvef", "nt_probnp", "nyha"])
    for c in ["lvef", "nt_probnp", "nyha"]:
        df[c] = df[c].astype(float)
    complete = np.isfinite(df[["lvef", "nt_probnp", "nyha"]]).all(axis=1)
    rows = []
    if recheck:
        rows.extend(
            (r.record_id, int(r.person_id), "ML_MISSING_FEATURES", "ml_not_scored",
             "nt_probnp/nyha/lvef", "high", None, "Thiếu giá trị hợp lệ để chạy ML", "ml")
            for r in df.loc[~complete].itertuples()
        )
    df = df.loc[complete].reset_index(drop=True)
    print(f"Đọc {len(df)} bản ghi đã qua bộ lọc luật ({time.time() - t0:.1f}s)")

    # Đặc trưng: 3 chỉ số lâm sàng liên quan chặt chẽ với nhau trong suy tim
    X = np.column_stack([df["lvef"], np.log(df["nt_probnp"].clip(lower=1)), df["nyha"]])

    t1 = time.time()
    score = np.empty(0)
    if len(X):
        rng = np.random.default_rng(seed)
        fit_idx = rng.choice(len(X), min(max_fit, len(X)), replace=False)
        model = IsolationForest(n_estimators=trees, contamination=contamination,
                                random_state=seed, n_jobs=-1).fit(X[fit_idx])
        score = -model.decision_function(X)
    flagged = score > 0
    print(f"Huấn luyện + chấm điểm: {time.time() - t1:.1f}s | gắn cờ {flagged.sum()} bản ghi")

    cur.execute(sql.SQL("DELETE FROM {} WHERE detected_by = 'ml'").format(findings))
    rows.extend(
        (r.record_id, int(r.person_id), "ML_IFOREST", "outlier", "nt_probnp/nyha/lvef", "high",
         f"{s:.4f}",
         f"Điểm bất thường {s:.3f}: LVEF={r.lvef:.0f}, NT-proBNP={r.nt_probnp:.0f}, NYHA={int(r.nyha)}",
         "ml")
        for r, s in zip(df[flagged].itertuples(), score[flagged])
    )
    execute_values(cur, sql.SQL("""INSERT INTO {}
        (record_id, person_id, rule_id, error_type, field, severity, observed_value, detail, detected_by)
        VALUES %s""").format(findings), rows)
    print(f"Đã ghi {len(rows)} phát hiện vào dq.{table} (detected_by = 'ml')")

if __name__ == "__main__":
    main()
