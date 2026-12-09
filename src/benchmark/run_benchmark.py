"""
BƯỚC 10: BENCHMARK end-to-end. Chạy toàn bộ pipeline cho N bản ghi, đo thời gian từng khâu,
lưu vào eval.benchmark_stages. CHÚ Ý: ghi đè dữ liệu bronze/silver/dq hiện có bằng bộ dữ liệu mới.

Chạy:
  python src/benchmark/run_benchmark.py --n 100000  --label n100k
  python src/benchmark/run_benchmark.py --n 1000000 --label n1m
"""
import argparse, os, pathlib, subprocess, sys, time
import psycopg2
from dotenv import load_dotenv
load_dotenv()

ROOT = pathlib.Path(__file__).resolve().parents[2]
PY = sys.executable


def stages(n, label):
    d = f"data/{label}"
    return [
        ("1_generate",          [PY, "src/generator/generate.py", "--n", str(n), "--seed", "42", "--out", d]),
        ("2_load_bronze",       [PY, "src/loader/load_bronze.py", "--data", d]),
        ("3_silver_omop",       [PY, "src/loader/run_sql.py", "src/sql/10_silver_omop.sql"]),
        ("4_rules",             [PY, "src/loader/run_sql.py", "src/rules/20_dq_rules.sql"]),
        ("5_isolation_forest",  [PY, "src/ml/isolation_forest.py", "--contamination", "0.012"]),
        ("6_group_errors",      [PY, "src/loader/run_sql.py", "src/sql/30_error_groups.sql"]),
        ("7_agent_stub",        [PY, "src/agent/agent_stub.py"]),
        ("8_auto_fix",          [PY, "src/execution/executor.py", "--auto"]),
        ("9_approve_suggested", [PY, "src/execution/executor.py", "--approve-suggested"]),
        ("10_eval_detection",   [PY, "src/evaluation/evaluate.py", "--label", label]),
        ("11_eval_correction",  [PY, "src/evaluation/evaluate_corrections.py", "--label", label]),
    ]


def connect():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, required=True, help="số bản ghi gốc")
    ap.add_argument("--label", required=True)
    args = ap.parse_args()

    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    times = []
    t_all = time.perf_counter()
    for name, cmd in stages(args.n, args.label):
        print(f"[{name}] đang chạy...", flush=True)
        t0 = time.perf_counter()
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        dt = time.perf_counter() - t0
        (logs / f"{args.label}_{name}.log").write_text(r.stdout + "\n" + r.stderr, encoding="utf-8")
        if r.returncode != 0:
            print(r.stdout[-1500:]); print(r.stderr[-1500:])
            raise SystemExit(f"Khâu {name} lỗi (xem logs/{args.label}_{name}.log)")
        times.append((name, dt))
        print(f"[{name}] xong trong {dt:.1f}s", flush=True)
    total = time.perf_counter() - t_all

    conn = connect()
    cur = conn.cursor()
    cur.execute("""CREATE TABLE IF NOT EXISTS eval.benchmark_stages (
        label TEXT, n_records INT, stage TEXT, seconds NUMERIC, created_at TIMESTAMP DEFAULT now())""")
    cur.execute("DELETE FROM eval.benchmark_stages WHERE label = %s", (args.label,))
    for name, dt in times:
        cur.execute("INSERT INTO eval.benchmark_stages (label, n_records, stage, seconds) VALUES (%s,%s,%s,%s)",
                    (args.label, args.n, name, round(dt, 2)))
    cur.execute("SELECT precision, recall FROM eval.detection_results WHERE run_label=%s AND error_type='ALL'", (args.label,))
    p, rc = cur.fetchone()
    cur.execute("SELECT accuracy, coverage FROM eval.correction_results WHERE run_label=%s AND error_type='ALL'", (args.label,))
    acc, cov = cur.fetchone()
    cur.execute("SELECT pg_size_pretty(pg_database_size(current_database()))")
    size = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM dq.findings"); nf = cur.fetchone()[0]
    cur.execute("SELECT count(*) FROM dq.error_groups"); ng = cur.fetchone()[0]
    conn.commit(); conn.close()

    t = dict(times)
    groups = [("Nạp dữ liệu thô", ["2_load_bronze"]),
              ("Chuẩn hóa sang OMOP", ["3_silver_omop"]),
              ("Phát hiện lỗi (luật + ML)", ["4_rules", "5_isolation_forest"]),
              ("Gom nhóm + Agent", ["6_group_errors", "7_agent_stub"]),
              ("Thực thi sửa lỗi", ["8_auto_fix", "9_approve_suggested"]),
              ("Đánh giá", ["10_eval_detection", "11_eval_correction"])]
    print(f"\n===== BENCHMARK {args.label}: {args.n:,} bản ghi gốc =====")
    pipeline = 0.0
    for title, keys in groups:
        s = sum(t[k] for k in keys)
        if title != "Đánh giá":
            pipeline += s
        print(f"{title:<28}{s:>10.1f} s")
    print("-" * 40)
    print(f"{'Pipeline (không tính sinh dữ liệu, đánh giá)':<46}{pipeline:>7.1f} s  ({src/pipeline/60:.1f} phút)")
    print(f"{'Tổng toàn bộ (kể cả sinh dữ liệu, đánh giá)':<46}{total:>7.1f} s  ({total/60:.1f} phút)")
    print(f"Băng thông nạp: {args.n / t['2_load_bronze']:,.0f} bản ghi/giây")
    print(f"Số phát hiện: {nf:,} | số nhóm lỗi: {ng} | kích thước CSDL: {size}")
    print(f"Phát hiện: Precision {float(p):.1%}, Recall {float(rc):.1%}")
    print(f"Sửa lỗi  : độ chính xác {float(acc):.1%}, độ phủ {float(cov):.1%}")

if __name__ == "__main__":
    main()