"""Database access helpers shared by the command line pipeline and dashboard."""
from __future__ import annotations

import os
from pathlib import Path

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL

# Project root is resolved from this source file, so commands can run from any
# working directory after the project environment has been activated.
SOURCE_ROOT = Path(__file__).resolve().parents[1]
ROOT = SOURCE_ROOT.parent
load_dotenv(ROOT / ".env")


def get_engine(database: str | None = None) -> Engine:
    """Create a pooled PostgreSQL engine from environment configuration."""
    url = URL.create(
        drivername="postgresql+psycopg2",
        username=os.getenv("POSTGRES_USER", "hf"),
        password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=database or os.getenv("POSTGRES_DB", "hfregistry"),
        query={"application_name": "hf_omop_dq_pipeline"},
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_recycle=1800,
        future=True,
    )


def _split_sql_statements(sql_text: str) -> list[str]:
    """Split plain SQL while ignoring semicolons inside comments and quotes.

    The initializer contains ordinary DDL (no procedural dollar-quoted blocks).
    This small scanner is safer than `str.split(';')`, which would split a
    comment or quoted text if it happened to contain a semicolon.
    """
    statements: list[str] = []
    current: list[str] = []
    in_single_quote = False
    in_double_quote = False
    in_line_comment = False
    in_block_comment = False
    index = 0

    while index < len(sql_text):
        char = sql_text[index]
        next_char = sql_text[index + 1] if index + 1 < len(sql_text) else ""

        if in_line_comment:
            current.append(char)
            if char == "\n":
                in_line_comment = False
            index += 1
            continue

        if in_block_comment:
            current.append(char)
            if char == "*" and next_char == "/":
                current.append(next_char)
                in_block_comment = False
                index += 2
            else:
                index += 1
            continue

        if in_single_quote:
            current.append(char)
            if char == "'":
                if next_char == "'":
                    current.append(next_char)  # SQL escaped quote: ''
                    index += 2
                    continue
                in_single_quote = False
            index += 1
            continue

        if in_double_quote:
            current.append(char)
            if char == '"':
                if next_char == '"':
                    current.append(next_char)
                    index += 2
                    continue
                in_double_quote = False
            index += 1
            continue

        if char == "-" and next_char == "-":
            current.extend((char, next_char))
            in_line_comment = True
            index += 2
        elif char == "/" and next_char == "*":
            current.extend((char, next_char))
            in_block_comment = True
            index += 2
        elif char == "'":
            current.append(char)
            in_single_quote = True
            index += 1
        elif char == '"':
            current.append(char)
            in_double_quote = True
            index += 1
        elif char == ";":
            statement = "".join(current).strip()
            if statement:
                statements.append(statement)
            current = []
            index += 1
        else:
            current.append(char)
            index += 1

    if in_single_quote or in_double_quote or in_block_comment:
        raise ValueError("SQL file contains an unterminated quote or block comment")

    trailing = "".join(current).strip()
    if trailing:
        statements.append(trailing)
    return statements


def execute_sql_file(engine: Engine, path: Path) -> None:
    """Execute each plain DDL statement in one database transaction."""
    statements = _split_sql_statements(path.read_text(encoding="utf-8"))
    with engine.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)


def read_sql(engine: Engine, query: str, params: dict | None = None) -> pd.DataFrame:
    """Read a parameterized query into a DataFrame."""
    import pandas as pd

    with engine.connect() as connection:
        return pd.read_sql_query(text(query), connection, params=params or {})
