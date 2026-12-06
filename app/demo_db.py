import pandas as pd
import psycopg2
from execution import executor as ex


def query(sql, params=None):
    conn = ex.connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)
    finally:
        conn.close()


def safe_query(statement, params=None):
    try:
        return query(statement, params)
    except psycopg2.Error:
        return None
