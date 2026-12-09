"""Chạy một file SQL trong Postgres:  python src/loader/run_sql.py src/sql/10_silver_omop.sql"""
import sys, os, time
import psycopg2
from dotenv import load_dotenv
load_dotenv()

def main():
    path = sys.argv[1]
    conn = psycopg2.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"), port=os.getenv("POSTGRES_PORT", 5432),
        user=os.getenv("POSTGRES_USER", "hf"), password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=os.getenv("POSTGRES_DB", "hfregistry"))
    conn.autocommit = True
    t = time.time()
    with conn.cursor() as cur:
        cur.execute(open(path, encoding="utf-8").read())
    print(f"Xong {path} trong {time.time() - t:.1f}s")
    conn.close()

if __name__ == "__main__":
    main()
