"""End-to-end PostgreSQL 16 integration test for Single Source + Hybrid Harmonizer + DQ Pipeline.

Creates an isolated test database `hfregistry_harmonizer_test`, runs the full flow:
  single_source (unseen_vn_abbrev) -> bronze.raw_source -> profile -> Harmonizer ->
  dry_run_preview (asserts cdm.* untouched) -> normalize_from_mapping -> validate_schema ->
  run_demo_check(engine, run_pipeline) -> gold.assess
"""
from __future__ import annotations

import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE_ROOT = ROOT / "src"
sys.path.insert(0, str(SOURCE_ROOT))
TEST_DB = "hfregistry_harmonizer_test"

from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
try:
    import psycopg2
except ImportError:
    import unittest
    raise unittest.SkipTest("requires psycopg2 and a local PostgreSQL 16 test server")

from agent.cdm_stub import run_demo_check
from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import dry_run_preview
from generator.single_source import build_single_source_dataset
from hf_omop_demo.bronze_etl import normalize_from_mapping
from hf_omop_demo.db import execute_sql_file, get_engine
from hf_omop_demo.gold import assess, demo_revision
from hf_omop_demo.pipeline import run_pipeline
from hf_omop_demo.schema_validation import validate_schema
from hf_omop_demo.source_loader import load_single_source_dataframe


def _pg_cfg(db: str) -> dict:
    return dict(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        user=os.getenv("POSTGRES_USER", "hf"),
        password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        dbname=db,
    )


def _create_test_db() -> None:
    conn = psycopg2.connect(**_pg_cfg("postgres"))
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    cur.execute(f"CREATE DATABASE {TEST_DB}")
    conn.close()

    conn = psycopg2.connect(**_pg_cfg(TEST_DB))
    conn.autocommit = True
    conn.cursor().execute((SOURCE_ROOT / "sql" / "init.sql").read_text(encoding="utf-8"))
    conn.close()


def _drop_test_db() -> None:
    conn = psycopg2.connect(**_pg_cfg("postgres"))
    conn.autocommit = True
    conn.cursor().execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
    conn.close()


def main() -> None:
    prev_db = os.environ.get("POSTGRES_DB")
    os.environ["POSTGRES_DB"] = TEST_DB
    _create_test_db()
    engine = get_engine()
    try:
        execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")
        ds = build_single_source_dataset(n=300, seed=42, preset="unseen_vn_abbrev")
        upload_info = load_single_source_dataframe(
            ds["df"], "unseen_vn_abbrev.csv", engine=engine, truth=ds["truth"], clean=ds["clean"]
        )
        assert upload_info["row_count"] == len(ds["df"])

        profile = profile_bronze_table(engine, table="bronze.raw_source", source_name="unseen_vn_abbrev.csv")
        has_google_key = bool(os.getenv("GOOGLE_AI_STUDIO_API_KEY", "").strip())
        mode = "hybrid" if has_google_key else "heuristic"
        orch = create_orchestrator_from_env(
            llm_backend_name="google_ai_studio" if has_google_key else "none"
        )
        spec = orch.propose_mapping(profile, mode=mode)

        # Dry-run MUST leave real cdm.* tables completely untouched (0 rows).
        preview = dry_run_preview(engine, spec, sample_rows=100, preview_rows=10)
        assert preview["counts"]["person"] > 0
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM cdm.person").scalar_one() == 0

        cdm_counts = normalize_from_mapping(spec, engine=engine, reviewer="e2e_test")
        assert cdm_counts["person"] == 100
        assert cdm_counts["condition_occurrence"] > 200
        assert cdm_counts["measurement"] >= cdm_counts["person"] * 8
        assert cdm_counts["drug_exposure"] > 0

        validate_schema(engine)

        checked = run_demo_check(engine, run_pipeline, report=lambda msg: None)
        assert checked is not None
        result, proposal_count = checked
        assert result["total_issues"] > 0, "Expected injected DQ issues to be detected"
        assert proposal_count > 0, "Expected cdm_stub proposals to be created"

        with engine.connect() as conn:
            rev = demo_revision(conn)
            assert rev is not None
            gate = assess(conn, 50)
            assert gate is not None and gate["run_id"] == result["run_id"]
            harm_status = conn.exec_driver_sql(
                "SELECT status FROM analytics.harmonization_run LIMIT 1"
            ).scalar_one()
            assert harm_status == "APPLIED"

        print(
            f"PASS E2E ({mode}): cdm={cdm_counts}, issues={result['total_issues']}, "
            f"proposals={proposal_count}, eligible={gate['eligible']}/{gate['total']}"
        )
    finally:
        engine.dispose()
        _drop_test_db()
        if prev_db is None:
            os.environ.pop("POSTGRES_DB", None)
        else:
            os.environ["POSTGRES_DB"] = prev_db


if __name__ == "__main__":
    main()
