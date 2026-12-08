"""
Nạp 3 file bệnh viện vào schema bronze (mọi cột là TEXT, giữ nguyên dữ liệu thô)
và nạp ground_truth + clean_truth vào schema eval.

Chạy:  python src/loader/load_bronze.py --data data/n100k
"""
import argparse, io, os
import pandas as pd
import psycopg2
from dotenv import load_dotenv

load_dotenv()

def connect():
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))

def copy_chunks(cur, schema, table, chunks):
    first = True
    for df in chunks:
        df = df.astype(str).replace({"nan": None, "None": None, "NaT": None})
        if first:
            cols = ", ".join(f'"{c}" TEXT' for c in df.columns)
            cur.execute(f"DROP TABLE IF EXISTS {schema}.{table}")
            cur.execute(f"CREATE TABLE {schema}.{table} ({cols})")
            first = False
        buf = io.StringIO()
        df.to_csv(buf, index=False, header=False, na_rep="\\N")
        buf.seek(0)
        cur.copy_expert(f"COPY {schema}.{table} FROM STDIN WITH (FORMAT csv, NULL '\\N')", buf)

TABLES = ["bronze.hospital_a", "bronze.hospital_b", "bronze.hospital_c",
          "eval.ground_truth", "eval.clean_truth"]


def load_all(data_dir):
    """Nạp 5 file trong `data_dir` vào Postgres (ghi đè các bảng cũ).
    Trả về {tên bảng: số dòng}. Lỗi giữa chừng thì rollback, kho chung không bị hỏng một nửa."""
    conn = connect()
    try:
        cur = conn.cursor()
        cs = 200_000
        copy_chunks(cur, "bronze", "hospital_a", pd.read_csv(f"{data_dir}/hospital_a.csv", dtype=str, chunksize=cs))
        copy_chunks(cur, "bronze", "hospital_b", pd.read_csv(f"{data_dir}/hospital_b.csv", dtype=str, chunksize=cs))
        copy_chunks(cur, "bronze", "hospital_c", pd.read_json(f"{data_dir}/hospital_c.jsonl", lines=True, chunksize=cs, dtype=str))
        copy_chunks(cur, "eval", "ground_truth", pd.read_csv(f"{data_dir}/ground_truth.csv", dtype=str, chunksize=cs))
        copy_chunks(cur, "eval", "clean_truth", pd.read_csv(f"{data_dir}/clean_truth.csv", dtype=str, chunksize=cs))
        conn.commit()
        counts = {}
        for t in TABLES:
            cur.execute(f"SELECT count(*) FROM {t}")
            counts[t] = cur.fetchone()[0]
        return counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    args = ap.parse_args()
    for t, n in load_all(args.data).items():
        print(f"{t}: {n} dòng")

if __name__ == "__main__":
    main()
