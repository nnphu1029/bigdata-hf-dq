"""Big Data scalability benchmark for the Hybrid Harmonization Pipeline on PostgreSQL 16.

Measures end-to-end performance across N = 10,000, 100,000, and 1,000,000 flat
`vn_hospital` rows (24 columns) using an isolated database (`hfregistry_scale_bench`)
that is always dropped in a `finally:` block.

Stages measured per scale N:
  1. Chunked streaming generation + PostgreSQL COPY into `bronze.raw_source`
     (chunk size 25,000 rows so Python peak RSS stays well under 500 MB)
  2. O(1) table profiling via `profile_bronze_table(..., sample_rows=1000)`
  3. O(1) Agent harmonization (`mode="heuristic"` and `mode="hybrid"` with
     `liquid_api` + `google_ai_studio` from `.env`)
  4. Dynamic SQL compilation (`compile_bronze_to_cdm_sql`) and in-database
     Bronze -> OMOP CDM 5.4 transformation (`normalize_from_mapping`)
"""
from __future__ import annotations

import argparse
import gc
import io
import json
import os
import resource
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import (
    compile_bronze_to_cdm_sql,
    get_bronze_columns,
    validate_mapping_spec,
)
from generator.generate import VALID_ICD
from generator.single_source import SCHEMA_PRESETS
from src.hf_omop_demo.bronze_etl import normalize_from_mapping
from src.hf_omop_demo.db import execute_sql_file
from src.hf_omop_demo.settings import DQSettings
from src.hf_omop_demo.source_loader import RAW_BRONZE_SCHEMA, RAW_BRONZE_TABLE, _ensure_source_upload_table

PROTECTED_DBS = {"hfregistry", "hfregistry_harmonizer_test", "postgres", "template0", "template1"}

VN_CFG = SCHEMA_PRESETS["vn_hospital"]
VN_SLOT_TO_COL: dict[str, str] = VN_CFG["columns"]
VN_WARD_COL: str = VN_CFG["include_ward_col"]
VN_COLUMNS: list[str] = list(VN_SLOT_TO_COL.values()) + [VN_WARD_COL]

VN_GT_SLOTS: dict[str, str] = {
    **{col: slot for slot, col in VN_SLOT_TO_COL.items()},
    VN_WARD_COL: "unmapped_ignore",
}


def _peak_rss_mb() -> float:
    """Return peak Python process RSS in MiB (Linux ru_maxrss is in KiB)."""
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _current_rss_mb() -> float:
    """Return current Python process VmRSS in MiB from /proc/self/status."""
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                kb = int(line.split()[1])
                return round(kb / 1024.0, 2)
    except OSError:
        pass
    return _peak_rss_mb()


def _make_pg_url(database: str) -> URL:
    return URL.create(
        drivername="postgresql+psycopg2",
        username=os.getenv("POSTGRES_USER", "hf"),
        password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=database,
        query={"application_name": "hf_omop_scale_bench"},
    )


def _create_isolated_database(db_name: str, statement_timeout_s: int = 600) -> Engine:
    if db_name in PROTECTED_DBS:
        raise ValueError(f"Refusing to create/drop protected database: {db_name!r}")

    admin_engine = create_engine(_make_pg_url("postgres"), isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin_engine.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            conn.exec_driver_sql(f'CREATE DATABASE "{db_name}"')
    finally:
        admin_engine.dispose()

    return create_engine(
        _make_pg_url(db_name),
        pool_pre_ping=True,
        pool_size=4,
        max_overflow=4,
        connect_args={"options": f"-c statement_timeout={int(statement_timeout_s * 1000)}"},
        future=True,
    )


def _drop_isolated_database(db_name: str, bench_engine: Engine | None) -> bool:
    if db_name in PROTECTED_DBS:
        raise ValueError(f"Refusing to drop protected database: {db_name!r}")

    if bench_engine is not None:
        bench_engine.dispose()

    admin_engine = create_engine(_make_pg_url("postgres"), isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin_engine.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            still_exists = conn.execute(
                text("SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = :db)"),
                {"db": db_name},
            ).scalar_one()
            return not bool(still_exists)
    finally:
        admin_engine.dispose()


def _reset_schemas(engine: Engine) -> None:
    """Drop all pipeline schemas and recreate cleanly from sql/init.sql + sql/00_schema.sql."""
    schemas = ("bronze", "silver", "dq", "proposals", "gold", "audit", "eval", "cdm", "dq_config", "analytics")
    init_sql = (ROOT / "sql" / "init.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        for schema in schemas:
            conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.exec_driver_sql(init_sql, execution_options={"no_parameters": True})
    execute_sql_file(engine, ROOT / "sql" / "00_schema.sql")


def _sample_phase_dates(start, end, count: int, phase_idx: int, rng: np.random.Generator) -> pd.DatetimeIndex:
    days = (end - start).days + 1
    if phase_idx == 0:
        lo, hi = 0, days
    else:
        days = min(days, 180)
        lo, hi = (days // 2, days) if phase_idx == 2 else (0, max(1, days // 2))
    return pd.Timestamp(start) + pd.to_timedelta(rng.integers(lo, hi, count), unit="D")


def generate_vn_hospital_chunk(
    start_idx: int,
    count: int,
    rng: np.random.Generator,
    settings: DQSettings,
) -> pd.DataFrame:
    """Generate a chunk of `count` realistic `vn_hospital` rows (all 24 columns) in low RAM.

    - Unique sequential `ma_ban_ghi` (`A-0000001` .. `C-1000000`)
    - Realistic `ma_bn` across ~N/3 patients (3 visits per patient, consistent
      hospital, gender, and birth_year per patient via deterministic patient hash)
    - Mirrors `generator/generate.py` + `generator/single_source.py` distributions
      and `DD/MM/YYYY`, `Nam`/`Nu`, `mg/dL`, `pg/mL`, `mmol/L`, `/min`, `mmHg` formats.
    """
    global_idx = np.arange(start_idx, start_idx + count, dtype=np.int64)
    patient_num = global_idx // 3  # 0-based patient ID across N/3 patients
    phase = global_idx % 3

    # Deterministic per-patient attributes so visits of the same patient agree across chunks.
    hosp_choices = np.array(["A", "B", "C"])
    hosp_bucket = (patient_num * 2654435761) % 100
    hosp = np.where(hosp_bucket < 40, hosp_choices[0], np.where(hosp_bucket < 75, hosp_choices[1], hosp_choices[2]))

    sex_bucket = ((patient_num * 1103515245 + 12345) >> 4) % 100
    gioi_tinh = np.where(sex_bucket < 55, "Nam", "Nu")

    age = 40 + (((patient_num * 6364136223846793005 + 1442695040888963407) >> 16) % 51)
    nam_sinh = (2025 - age).astype(np.int64)

    ma_ban_ghi = [f"{h}-{i + 1:07d}" for h, i in zip(hosp, global_idx)]
    ma_bn = [f"{h}P{p + 1:07d}" for h, p in zip(hosp, patient_num)]

    # Dates aligned to DQSettings reference/current windows
    admit = np.empty(count, dtype="datetime64[ns]")
    for ph, start_d, end_d in (
        (0, settings.reference_start, settings.reference_end),
        (1, settings.current_start, settings.current_end),
        (2, settings.current_start, settings.current_end),
    ):
        mask = phase == ph
        m_cnt = int(mask.sum())
        if m_cnt > 0:
            admit[mask] = _sample_phase_dates(start_d, end_d, m_cnt, ph, rng).to_numpy()

    admit_s = pd.Series(admit)
    ngay_nhap_vien = admit_s.dt.strftime("%d/%m/%Y")

    # Clinical measurements
    lvef = np.clip(rng.normal(38.0, 12.0, count), 10.0, 72.0).round(0)
    nt_probnp = (np.exp(rng.normal(7.0, 1.0, count)) * (1.0 + np.clip(45.0 - lvef, 0.0, None) / 30.0)).round(0)
    bnp = (nt_probnp / rng.uniform(3.0, 7.0, count)).round(1)
    creatinine = np.clip(rng.lognormal(0.2, 0.35, count), 0.4, 6.0).round(2)
    kali = np.clip(rng.normal(4.3, 0.5, count), 2.8, 6.5).round(1)
    nhip_tim = np.clip(rng.normal(78.0, 11.0, count), 45.0, 120.0).round(0)
    huyet_ap_tam_thu = np.clip(rng.normal(125.0, 15.0, count), 85.0, 175.0).round(0)
    huyet_ap_tam_truong = (huyet_ap_tam_thu * rng.uniform(0.52, 0.71, count)).round(0)

    # Inject small realistic error rates (matching ERROR_RATES)
    miss_lvef = rng.random(count) < 0.01
    miss_ntp = rng.random(count) < 0.01
    lvef = np.where(miss_lvef, np.nan, lvef)
    nt_probnp = np.where(miss_ntp, np.nan, nt_probnp)

    unit_err = rng.random(count) < 0.015
    creatinine_unit_override = np.where(unit_err, "DEMO_UNMAPPED_UNIT", "")

    ma_icd10 = rng.choice(VALID_ICD, size=count, p=[0.10, 0.15, 0.55, 0.10, 0.10])
    has_drug = rng.random(count) < 0.70
    drug_choices = rng.choice(["DEMO_DRUG_1", "DEMO_DRUG_2", "DEMO_DRUG_3"], size=count)
    ma_thuoc = np.where(has_drug, drug_choices, "")
    so_ngay_dung_thuoc = rng.choice([7, 14, 28], size=count)
    drug_end_s = admit_s + pd.to_timedelta(so_ngay_dung_thuoc - 1, unit="D")
    ngay_ket_thuc_thuoc = drug_end_s.dt.strftime("%d/%m/%Y")

    khoa_dieu_tri = rng.choice(["Noi tim mach", "Cap cuu", "Hoi suc"], size=count)

    df = pd.DataFrame(
        {
            "ma_ban_ghi": ma_ban_ghi,
            "ma_bn": ma_bn,
            "gioi_tinh": gioi_tinh,
            "nam_sinh": nam_sinh,
            "ngay_nhap_vien": ngay_nhap_vien,
            "ma_icd10": ma_icd10,
            "ngay_ket_thuc_benh": "",
            "condition_concept_override": "",
            "lvef_pct": lvef,
            "bnp_pgml": bnp,
            "nt_probnp_pgml": nt_probnp,
            "creatinine_mgdl": creatinine,
            "kali_mmol": kali,
            "nhip_tim": nhip_tim,
            "huyet_ap_tam_thu": huyet_ap_tam_thu,
            "huyet_ap_tam_truong": huyet_ap_tam_truong,
            "lvef_range_low": 10,
            "lvef_range_high": 80,
            "creatinine_unit_override": creatinine_unit_override,
            "ma_thuoc": ma_thuoc,
            "ngay_bat_dau_thuoc": ngay_nhap_vien,
            "ngay_ket_thuc_thuoc": ngay_ket_thuc_thuoc,
            "so_ngay_dung_thuoc": so_ngay_dung_thuoc,
            "khoa_dieu_tri": khoa_dieu_tri,
        }
    )
    return df[VN_COLUMNS]


def stream_copy_vn_hospital(
    engine: Engine,
    total_rows: int,
    chunk_size: int,
    seed: int,
    source_name: str,
) -> dict[str, float | int]:
    """Generate and stream-COPY `total_rows` rows in chunks into `bronze.raw_source`."""
    settings = DQSettings.from_env()
    rng = np.random.default_rng(seed)

    quoted_cols = ", ".join(f'"{c}"' for c in VN_COLUMNS)
    col_defs = ", ".join(f'"{c}" TEXT' for c in VN_COLUMNS)
    copy_sql = (
        f'COPY "{RAW_BRONZE_SCHEMA}"."{RAW_BRONZE_TABLE}" ({quoted_cols}) '
        f"FROM STDIN WITH (FORMAT csv, NULL '\\N')"
    )

    gen_s = 0.0
    copy_s = 0.0
    rows_loaded = 0

    raw_conn = engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        t_ddl = time.perf_counter()
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{RAW_BRONZE_SCHEMA}"')
        cur.execute(f'DROP TABLE IF EXISTS "{RAW_BRONZE_SCHEMA}"."{RAW_BRONZE_TABLE}"')
        cur.execute(f'CREATE TABLE "{RAW_BRONZE_SCHEMA}"."{RAW_BRONZE_TABLE}" ({col_defs})')
        copy_s += time.perf_counter() - t_ddl

        for start in range(0, total_rows, chunk_size):
            cnt = min(chunk_size, total_rows - start)

            t_g0 = time.perf_counter()
            chunk_df = generate_vn_hospital_chunk(start, cnt, rng, settings)
            gen_s += time.perf_counter() - t_g0

            t_c0 = time.perf_counter()
            buf = io.StringIO()
            chunk_df.to_csv(buf, index=False, header=False, na_rep="\\N")
            buf.seek(0)
            cur.copy_expert(copy_sql, buf)
            copy_s += time.perf_counter() - t_c0

            rows_loaded += cnt
            buf.close()
            del buf, chunk_df

        t_meta = time.perf_counter()
        _ensure_source_upload_table(cur)
        cur.execute(
            """
            INSERT INTO analytics.source_upload
                (upload_id, source_name, target_table, row_count, column_count, columns_json)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                str(uuid.uuid4()),
                source_name,
                f"{RAW_BRONZE_SCHEMA}.{RAW_BRONZE_TABLE}",
                rows_loaded,
                len(VN_COLUMNS),
                json.dumps(VN_COLUMNS, ensure_ascii=False),
            ),
        )
        raw_conn.commit()
        copy_s += time.perf_counter() - t_meta
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()

    gc.collect()
    return {
        "rows_loaded": rows_loaded,
        "gen_s": round(gen_s, 4),
        "bronze_copy_s": round(copy_s, 4),
        "ingest_total_s": round(gen_s + copy_s, 4),
        "copy_rows_per_s": round(rows_loaded / max(copy_s, 1e-9), 1),
    }


def _slot_accuracy(spec) -> float:
    if not spec.mappings:
        return 0.0
    ok = sum(1 for m in spec.mappings if VN_GT_SLOTS.get(m.source_column) == m.semantic_slot)
    return round(ok / len(spec.mappings), 4)


def run_scale(
    engine: Engine,
    orch,
    n_rows: int,
    chunk_size: int,
    seed: int,
    sample_rows: int,
    statement_timeout_s: int,
) -> dict:
    source_name = f"vn_hospital_n{n_rows}"
    print(f"\n=== Scale N = {n_rows:,} (chunk={chunk_size:,}) ===", flush=True)

    _reset_schemas(engine)

    # 1) Streaming chunked generation + PostgreSQL COPY
    ingest = stream_copy_vn_hospital(engine, n_rows, chunk_size, seed, source_name)
    print(
        f"  [1/4 Bronze COPY] loaded={ingest['rows_loaded']:,} | "
        f"copy={ingest['bronze_copy_s']:.3f}s ({ingest['copy_rows_per_s']:,.0f} rows/s) | "
        f"gen={ingest['gen_s']:.3f}s | rss={_current_rss_mb():.1f}MB (peak={_peak_rss_mb():.1f}MB)",
        flush=True,
    )

    # 2) O(1) Bronze profiling
    t_p0 = time.perf_counter()
    profile = profile_bronze_table(
        engine,
        table="bronze.raw_source",
        source_name=source_name,
        sample_rows=sample_rows,
    )
    profile_o1_s = round(time.perf_counter() - t_p0, 4)
    print(
        f"  [2/4 Profile O(1)] sample={profile.sample_size} / total={profile.row_count:,} | "
        f"time={profile_o1_s:.4f}s",
        flush=True,
    )

    # 3) Agent inference (heuristic + hybrid)
    t_h0 = time.perf_counter()
    spec_heur = orch.propose_mapping(profile, mode="heuristic", source_table="bronze.raw_source")
    agent_heuristic_s = round(time.perf_counter() - t_h0, 4)

    agent_hybrid_s: float | None = None
    agent_input_tokens = 0
    agent_output_tokens = 0
    escalated_cols = 0
    system1_backend = spec_heur.metrics.system1_backend
    system2_backend = "none"
    hybrid_error: str | None = None
    spec_for_etl = spec_heur

    t_hy0 = time.perf_counter()
    try:
        spec_hybrid = orch.propose_mapping(profile, mode="hybrid", source_table="bronze.raw_source")
        agent_hybrid_s = round(time.perf_counter() - t_hy0, 4)
        agent_input_tokens = int(spec_hybrid.metrics.input_tokens)
        agent_output_tokens = int(spec_hybrid.metrics.output_tokens)
        escalated_cols = int(spec_hybrid.metrics.escalated_to_llm)
        system1_backend = spec_hybrid.metrics.system1_backend
        system2_backend = spec_hybrid.metrics.system2_backend
        spec_for_etl = spec_hybrid
    except Exception as exc:
        agent_hybrid_s = round(time.perf_counter() - t_hy0, 4)
        hybrid_error = f"{type(exc).__name__}: {exc}"
        print(f"  [WARN] hybrid mode failed ({hybrid_error}); falling back to heuristic spec for SQL.", flush=True)

    slot_acc = _slot_accuracy(spec_for_etl)
    print(
        f"  [3/4 Agent O(1)] heur={agent_heuristic_s:.4f}s | hybrid={agent_hybrid_s:.4f}s | "
        f"sys1={system1_backend} sys2={system2_backend} | esc={escalated_cols}/{len(spec_for_etl.mappings)} | "
        f"tok=({agent_input_tokens}/{agent_output_tokens}) | acc={slot_acc:.4f}",
        flush=True,
    )

    # 4) SQL compile + Bronze -> OMOP CDM transform
    avail_cols = get_bronze_columns(engine, "bronze.raw_source")
    val_errors = validate_mapping_spec(spec_for_etl, avail_cols)
    if val_errors:
        print(f"  [WARN] Selected spec validation failed ({val_errors}); using heuristic spec.", flush=True)
        spec_for_etl = spec_heur
        slot_acc = _slot_accuracy(spec_for_etl)

    t_c0 = time.perf_counter()
    _compiled_sql = compile_bronze_to_cdm_sql(spec_for_etl, avail_cols, source_table="bronze.raw_source")
    sql_compile_ms = round((time.perf_counter() - t_c0) * 1000.0, 3)

    cdm_counts = {"person": 0, "condition_occurrence": 0, "measurement": 0, "drug_exposure": 0}
    status = "OK"
    transform_error: str | None = None

    t_tr0 = time.perf_counter()
    try:
        cdm_counts = normalize_from_mapping(spec_for_etl, engine=engine, reviewer="scale_bench")
        sql_transform_s = round(time.perf_counter() - t_tr0, 4)
    except Exception as exc:
        sql_transform_s = round(time.perf_counter() - t_tr0, 4)
        status = "FAILED"
        transform_error = f"{type(exc).__name__}: {exc}"
        print(f"  [ERROR] SQL transform failed after {sql_transform_s:.2f}s: {transform_error}", flush=True)

    cdm_total_rows = int(sum(cdm_counts.values()))
    transform_rows_per_s = round(n_rows / max(sql_transform_s, 1e-9), 1)
    cdm_out_rows_per_s = round(cdm_total_rows / max(sql_transform_s, 1e-9), 1)
    peak_rss_mb = _peak_rss_mb()
    current_rss_mb = _current_rss_mb()

    print(
        f"  [4/4 SQL ETL] compile={sql_compile_ms:.3f}ms | transform={sql_transform_s:.3f}s "
        f"({transform_rows_per_s:,.0f} raw rows/s, {cdm_out_rows_per_s:,.0f} CDM rows/s) | "
        f"status={status} | CDM={cdm_counts} | peak_rss={peak_rss_mb:.1f}MB",
        flush=True,
    )

    return {
        "n_rows": n_rows,
        "status": status,
        "gen_s": ingest["gen_s"],
        "bronze_copy_s": ingest["bronze_copy_s"],
        "ingest_total_s": ingest["ingest_total_s"],
        "copy_rows_per_s": ingest["copy_rows_per_s"],
        "profile_o1_s": profile_o1_s,
        "agent_heuristic_s": agent_heuristic_s,
        "agent_hybrid_s": agent_hybrid_s,
        "agent_input_tokens": agent_input_tokens,
        "agent_output_tokens": agent_output_tokens,
        "escalated_cols": escalated_cols,
        "system1_backend": system1_backend,
        "system2_backend": system2_backend,
        "slot_accuracy": slot_acc,
        "sql_compile_ms": sql_compile_ms,
        "sql_transform_s": sql_transform_s,
        "transform_rows_per_s": transform_rows_per_s,
        "cdm_out_rows_per_s": cdm_out_rows_per_s,
        "cdm_person": int(cdm_counts.get("person", 0)),
        "cdm_condition_occurrence": int(cdm_counts.get("condition_occurrence", 0)),
        "cdm_measurement": int(cdm_counts.get("measurement", 0)),
        "cdm_drug_exposure": int(cdm_counts.get("drug_exposure", 0)),
        "cdm_total_rows": cdm_total_rows,
        "current_rss_mb": current_rss_mb,
        "peak_rss_mb": peak_rss_mb,
        "hybrid_error": hybrid_error,
        "transform_error": transform_error,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="PostgreSQL 16 Big Data scalability benchmark (10K / 100K / 1M).")
    ap.add_argument("--scales", nargs="+", type=int, default=[10_000, 100_000, 1_000_000])
    ap.add_argument("--chunk-size", type=int, default=25_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--sample-rows", type=int, default=1000)
    ap.add_argument("--statement-timeout-s", type=int, default=600)
    ap.add_argument("--db-name", default="hfregistry_scale_bench")
    args = ap.parse_args()

    if args.db_name in PROTECTED_DBS:
        raise SystemExit(f"ERROR: Refusing to touch protected database {args.db_name!r}.")

    orch = create_orchestrator_from_env()
    print(
        f"Starting scalability benchmark on isolated DB '{args.db_name}' | "
        f"scales={args.scales} | chunk_size={args.chunk_size:,} | "
        f"sys1={orch.decision_backend.name} | sys2={orch.llm_backend.name if orch.llm_backend else 'none'}",
        flush=True,
    )

    bench_engine: Engine | None = None
    results: list[dict] = []
    db_dropped = False

    try:
        bench_engine = _create_isolated_database(args.db_name, statement_timeout_s=args.statement_timeout_s)
        for n_rows in args.scales:
            row = run_scale(
                engine=bench_engine,
                orch=orch,
                n_rows=n_rows,
                chunk_size=args.chunk_size,
                seed=args.seed,
                sample_rows=args.sample_rows,
                statement_timeout_s=args.statement_timeout_s,
            )
            results.append(row)
    finally:
        db_dropped = _drop_isolated_database(args.db_name, bench_engine)
        print(f"\n[CLEANUP] Isolated DB '{args.db_name}' dropped={db_dropped}", flush=True)

    out_dir = ROOT / "outputs" / "runs" / "scalability_benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    csv_path = out_dir / f"scalability_{stamp}.csv"
    json_path = out_dir / f"scalability_{stamp}.json"

    df = pd.DataFrame(results)
    df.to_csv(csv_path, index=False)
    payload = {
        "timestamp_utc": stamp,
        "db_name": args.db_name,
        "db_dropped": db_dropped,
        "chunk_size": args.chunk_size,
        "sample_rows": args.sample_rows,
        "scales": args.scales,
        "results": results,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    summary_cols = [
        "n_rows",
        "status",
        "bronze_copy_s",
        "copy_rows_per_s",
        "profile_o1_s",
        "agent_heuristic_s",
        "agent_hybrid_s",
        "agent_input_tokens",
        "agent_output_tokens",
        "sql_compile_ms",
        "sql_transform_s",
        "transform_rows_per_s",
        "cdm_person",
        "cdm_condition_occurrence",
        "cdm_measurement",
        "cdm_drug_exposure",
        "peak_rss_mb",
    ]
    print("\n=== SCALABILITY BENCHMARK SUMMARY ===")
    print(df[[c for c in summary_cols if c in df.columns]].to_string(index=False))
    print(f"\nSaved CSV:  {csv_path}")
    print(f"Saved JSON: {json_path}")


if __name__ == "__main__":
    main()
