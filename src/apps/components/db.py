"""Cached database engine and safe query helpers for Streamlit views."""
from __future__ import annotations

import pandas as pd
import streamlit as st
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from hf_omop_demo.db import get_engine


@st.cache_resource
def database_engine() -> Engine:
    return get_engine()


def safe_query(sql: str, params: dict | None = None, *, engine: Engine | None = None) -> pd.DataFrame | None:
    try:
        with (engine or database_engine()).connect() as conn:
            return pd.read_sql_query(text(sql), conn, params=params)
    except (SQLAlchemyError, pd.errors.DatabaseError):
        return None
