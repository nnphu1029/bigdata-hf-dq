"""Big Data scalability benchmark for the Hybrid Harmonization Pipeline on PostgreSQL 16."""
from __future__ import annotations

import argparse, gc, io, json, os, resource, sys, time, uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, URL

SOURCE_ROOT = Path(__file__).resolve().parents[2]
ROOT = SOURCE_ROOT.parent
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))
load_dotenv(ROOT / ".env")

from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import compile_bronze_to_cdm_sql, get_bronze_columns, validate_mapping_spec
from generator.generate import VALID_ICD
from generator.single_source import SCHEMA_PRESETS
from hf_omop_demo.bronze_etl import normalize_from_mapping
from hf_omop_demo.db import execute_sql_file
from hf_omop_demo.settings import DQSettings
from hf_omop_demo.source_loader import RAW_BRONZE_SCHEMA, RAW_BRONZE_TABLE, _ensure_source_upload_table

PROTECTED_DBS = {"hfregistry", "hfregistry_harmonizer_test", "postgres", "template0", "template1"}
VN_CFG = SCHEMA_PRESETS["vn_hospital"]
VN_SLOT_TO_COL: dict[str, str] = VN_CFG["columns"]
VN_WARD_COL: str = VN_CFG["include_ward_col"]
VN_COLUMNS: list[str] = list(VN_SLOT_TO_COL.values()) + [VN_WARD_COL]
VN_GT_SLOTS: dict[str, str] = {**{c: s for s, c in VN_SLOT_TO_COL.items()}, VN_WARD_COL: "unmapped_ignore"}
SUMMARY_COLS = [
    "n_rows", "status", "bronze_copy_s", "copy_rows_per_s", "profile_o1_s",
    "agent_heuristic_s", "agent_hybrid_s", "agent_input_tokens", "agent_output_tokens",
    "sql_compile_ms", "sql_transform_s", "transform_rows_per_s",
    "cdm_person", "cdm_condition_occurrence", "cdm_measurement", "cdm_drug_exposure", "peak_rss_mb",
]


def _peak_rss_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def _current_rss_mb() -> float:
    try:
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024.0, 2)
    except OSError:
        pass
    return _peak_rss_mb()


def _pg_url(database: str) -> URL:
    return URL.create(
        drivername="postgresql+psycopg2",
        username=os.getenv("POSTGRES_USER", "hf"),
        password=os.getenv("POSTGRES_PASSWORD", "hf_password"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        database=database,
        query={"application_name": "hf_omop_scale_bench"},
    )


def _admin_db_op(db_name: str, *, create: bool) -> bool:
    if db_name in PROTECTED_DBS:
        raise ValueError(f"Refusing to modify protected database: {db_name!r}")
    admin = create_engine(_pg_url("postgres"), isolation_level="AUTOCOMMIT", future=True)
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')
            if create:
                conn.exec_driver_sql(f'CREATE DATABASE "{db_name}"')
                return True
            return not bool(conn.execute(text("SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = :db)"), {"db": db_name}).scalar_one())
    finally:
        admin.dispose()


def _create_isolated_database(db_name: str, statement_timeout_s: int = 600) -> Engine:
    _admin_db_op(db_name, create=True)
    return create_engine(
        _pg_url(db_name), pool_pre_ping=True, pool_size=4, max_overflow=4,
        connect_args={"options": f"-c statement_timeout={int(statement_timeout_s * 1000)}"}, future=True,
    )


def _drop_isolated_database(db_name: str, bench_engine: Engine | None) -> bool:
    if bench_engine is not None:
        bench_engine.dispose()
    return _admin_db_op(db_name, create=False)


def _reset_schemas(engine: Engine) -> None:
    init_sql = (SOURCE_ROOT / "sql" / "init.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        for s in ("bronze", "silver", "dq", "proposals", "gold", "audit", "eval", "cdm", "dq_config", "analytics"):
            conn.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{s}" CASCADE')
        conn.exec_driver_sql(init_sql, execution_options={"no_parameters": True})
    execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")


def _sample_phase_dates(start, end, count: int, phase_idx: int, rng: np.random.Generator) -> pd.DatetimeIndex:
    days = (end - start).days + 1
    if phase_idx == 0:
        lo, hi = 0, days
    else:
        days = min(days, 180)
        lo, hi = (days // 2, days) if phase_idx == 2 else (0, max(1, days // 2))
    return pd.Timestamp(start) + pd.to_timedelta(rng.integers(lo, hi, count), unit="D")


def generate_vn_hospital_chunk(start_idx: int, count: int, rng: np.random.Generator, settings: DQSettings) -> pd.DataFrame:
    """Generate `count` realistic `vn_hospital` rows (24 columns) with low peak RAM."""
    g_idx = np.arange(start_idx, start_idx + count, dtype=np.int64)
    p_num, phase = g_idx // 3, g_idx % 3
    hb = (p_num * 2654435761) % 100
    hosp = np.where(hb < 40, "A", np.where(hb < 75, "B", "C"))
    admit = np.empty(count, dtype="datetime64[ns]")
    for ph, s_d, e_d in ((0, settings.reference_start, settings.reference_end), (1, settings.current_start, settings.current_end), (2, settings.current_start, settings.current_end)):
        mask = phase == ph
        if (m_cnt := int(mask.sum())) > 0:
            admit[mask] = _sample_phase_dates(s_d, e_d, m_cnt, ph, rng).to_numpy()
    admit_s = pd.Series(admit)
    ngay_nv = admit_s.dt.strftime("%d/%m/%Y")
    lvef = np.clip(rng.normal(38.0, 12.0, count), 10.0, 72.0).round(0)
    nt_probnp = (np.exp(rng.normal(7.0, 1.0, count)) * (1.0 + np.clip(45.0 - lvef, 0.0, None) / 30.0)).round(0)
    sbp = np.clip(rng.normal(125.0, 15.0, count), 85.0, 175.0).round(0)
    drug_days = rng.choice([7, 14, 28], size=count)
    return pd.DataFrame({
        "ma_ban_ghi": [f"{h}-{i + 1:07d}" for h, i in zip(hosp, g_idx)],
        "ma_bn": [f"{h}P{p + 1:07d}" for h, p in zip(hosp, p_num)],
        "gioi_tinh": np.where((((p_num * 1103515245 + 12345) >> 4) % 100) < 55, "Nam", "Nu"),
        "nam_sinh": (2025 - (40 + (((p_num * 6364136223846793005 + 1442695040888963407) >> 16) % 51))).astype(np.int64),
        "ngay_nhap_vien": ngay_nv,
        "ma_icd10": rng.choice(VALID_ICD, size=count, p=[0.10, 0.15, 0.55, 0.10, 0.10]),
        "ngay_ket_thuc_benh": "", "condition_concept_override": "",
        "lvef_pct": np.where(rng.random(count) < 0.01, np.nan, lvef),
        "bnp_pgml": (nt_probnp / rng.uniform(3.0, 7.0, count)).round(1),
        "nt_probnp_pgml": np.where(rng.random(count) < 0.01, np.nan, nt_probnp),
        "creatinine_mgdl": np.clip(rng.lognormal(0.2, 0.35, count), 0.4, 6.0).round(2),
        "kali_mmol": np.clip(rng.normal(4.3, 0.5, count), 2.8, 6.5).round(1),
        "nhip_tim": np.clip(rng.normal(78.0, 11.0, count), 45.0, 120.0).round(0),
        "huyet_ap_tam_thu": sbp,
        "huyet_ap_tam_truong": (sbp * rng.uniform(0.52, 0.71, count)).round(0),
        "lvef_range_low": 10, "lvef_range_high": 80,
        "creatinine_unit_override": np.where(rng.random(count) < 0.015, "DEMO_UNMAPPED_UNIT", ""),
        "ma_thuoc": np.where(rng.random(count) < 0.70, rng.choice(["DEMO_DRUG_1", "DEMO_DRUG_2", "DEMO_DRUG_3"], size=count), ""),
        "ngay_bat_dau_thuoc": ngay_nv,
        "ngay_ket_thuc_thuoc": (admit_s + pd.to_timedelta(drug_days - 1, unit="D")).dt.strftime("%d/%m/%Y"),
        "so_ngay_dung_thuoc": drug_days,
        "khoa_dieu_tri": rng.choice(["Noi tim mach", "Cap cuu", "Hoi suc"], size=count),
    })[VN_COLUMNS]


def stream_copy_vn_hospital(engine: Engine, total_rows: int, chunk_size: int, seed: int, source_name: str) -> dict[str, float | int]:
    """Generate and stream-COPY `total_rows` rows in chunks into `bronze.raw_source`."""
    settings, rng = DQSettings.from_env(), np.random.default_rng(seed)
    quoted_cols = ", ".join(f'"{c}"' for c in VN_COLUMNS)
    col_defs = ", ".join(f'"{c}" TEXT' for c in VN_COLUMNS)
    copy_sql = f'COPY "{RAW_BRONZE_SCHEMA}"."{RAW_BRONZE_TABLE}" ({quoted_cols}) FROM STDIN WITH (FORMAT csv, NULL \'\\N\')'

    gen_s = copy_s = 0.0
    rows_loaded = 0
    raw_conn = engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        t0 = time.perf_counter()
        cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{RAW_BRONZE_SCHEMA}"')
        cur.execute(f'DROP TABLE IF EXISTS "{RAW_BRONZE_SCHEMA}"."{RAW_BRONZE_TABLE}"')
        cur.execute(f'CREATE TABLE "{RAW_BRONZE_SCHEMA}"."{RAW_BRONZE_TABLE}" ({col_defs})')
        copy_s += time.perf_counter() - t0
        for start in range(0, total_rows, chunk_size):
            cnt = min(chunk_size, total_rows - start)
            tg = time.perf_counter()
            chunk_df = generate_vn_hospital_chunk(start, cnt, rng, settings)
            gen_s += time.perf_counter() - tg
            tc = time.perf_counter()
            buf = io.StringIO()
            chunk_df.to_csv(buf, index=False, header=False, na_rep="\\N")
            buf.seek(0)
            cur.copy_expert(copy_sql, buf)
            copy_s += time.perf_counter() - tc
            rows_loaded += cnt
            buf.close()
            del buf, chunk_df
        tm = time.perf_counter()
        _ensure_source_upload_table(cur)
        cur.execute(
            "INSERT INTO analytics.source_upload (upload_id, source_name, target_table, row_count, column_count, columns_json) VALUES (%s, %s, %s, %s, %s, %s)",
            (str(uuid.uuid4()), source_name, f"{RAW_BRONZE_SCHEMA}.{RAW_BRONZE_TABLE}", rows_loaded, len(VN_COLUMNS), json.dumps(VN_COLUMNS, ensure_ascii=False)),
        )
        raw_conn.commit()
        copy_s += time.perf_counter() - tm
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()
    gc.collect()
    return {
        "rows_loaded": rows_loaded, "gen_s": round(gen_s, 4), "bronze_copy_s": round(copy_s, 4),
        "ingest_total_s": round(gen_s + copy_s, 4), "copy_rows_per_s": round(rows_loaded / max(copy_s, 1e-9), 1),
    }


def _slot_accuracy(spec) -> float:
    return round(sum(1 for m in spec.mappings if VN_GT_SLOTS.get(m.source_column) == m.semantic_slot) / len(spec.mappings), 4) if spec.mappings else 0.0


def run_scale(engine: Engine, orch, n_rows: int, chunk_size: int, seed: int, sample_rows: int, statement_timeout_s: int = 600) -> dict:
    source_name = f"vn_hospital_n{n_rows}"
    print(f"\n=== Scale N = {n_rows:,} (chunk={chunk_size:,}) ===", flush=True)
    _reset_schemas(engine)

    ingest = stream_copy_vn_hospital(engine, n_rows, chunk_size, seed, source_name)
    print(f"  [1/4 Bronze COPY] loaded={ingest['rows_loaded']:,} | copy={ingest['bronze_copy_s']:.3f}s ({ingest['copy_rows_per_s']:,.0f} rows/s) | gen={ingest['gen_s']:.3f}s | rss={_current_rss_mb():.1f}MB (peak={_peak_rss_mb():.1f}MB)", flush=True)

    t0 = time.perf_counter()
    profile = profile_bronze_table(engine, table="bronze.raw_source", source_name=source_name, sample_rows=sample_rows)
    profile_o1_s = round(time.perf_counter() - t0, 4)
    print(f"  [2/4 Profile O(1)] sample={profile.sample_size} / total={profile.row_count:,} | time={profile_o1_s:.4f}s", flush=True)

    t0 = time.perf_counter()
    spec_heur = orch.propose_mapping(profile, mode="heuristic", source_table="bronze.raw_source")
    agent_heur_s = round(time.perf_counter() - t0, 4)
    in_tok = out_tok = esc_cols = 0
    sys1, sys2, hybrid_err, spec_etl = spec_heur.metrics.system1_backend, "none", None, spec_heur
    t0 = time.perf_counter()
    try:
        spec_hyb = orch.propose_mapping(profile, mode="hybrid", source_table="bronze.raw_source")
        agent_hyb_s = round(time.perf_counter() - t0, 4)
        in_tok, out_tok, esc_cols = int(spec_hyb.metrics.input_tokens), int(spec_hyb.metrics.output_tokens), int(spec_hyb.metrics.escalated_to_llm)
        sys1, sys2, spec_etl = spec_hyb.metrics.system1_backend, spec_hyb.metrics.system2_backend, spec_hyb
    except Exception as exc:
        agent_hyb_s, hybrid_err = round(time.perf_counter() - t0, 4), f"{type(exc).__name__}: {exc}"
        print(f"  [WARN] hybrid mode failed ({hybrid_err}); falling back to heuristic spec.", flush=True)

    slot_acc = _slot_accuracy(spec_etl)
    print(f"  [3/4 Agent O(1)] heur={agent_heur_s:.4f}s | hybrid={agent_hyb_s:.4f}s | sys1={sys1} sys2={sys2} | esc={esc_cols}/{len(spec_etl.mappings)} | tok=({in_tok}/{out_tok}) | acc={slot_acc:.4f}", flush=True)

    avail_cols = get_bronze_columns(engine, "bronze.raw_source")
    if val_errors := validate_mapping_spec(spec_etl, avail_cols):
        print(f"  [WARN] Spec validation failed ({val_errors}); using heuristic spec.", flush=True)
        spec_etl, slot_acc = spec_heur, _slot_accuracy(spec_heur)

    t0 = time.perf_counter()
    compile_bronze_to_cdm_sql(spec_etl, avail_cols, source_table="bronze.raw_source")
    sql_compile_ms = round((time.perf_counter() - t0) * 1000.0, 3)

    cdm_counts, status, transform_err = {"person": 0, "condition_occurrence": 0, "measurement": 0, "drug_exposure": 0}, "OK", None
    t0 = time.perf_counter()
    try:
        cdm_counts = normalize_from_mapping(spec_etl, engine=engine, reviewer="scale_bench")
        sql_transform_s = round(time.perf_counter() - t0, 4)
    except Exception as exc:
        sql_transform_s, status, transform_err = round(time.perf_counter() - t0, 4), "FAILED", f"{type(exc).__name__}: {exc}"
        print(f"  [ERROR] SQL transform failed after {sql_transform_s:.2f}s: {transform_err}", flush=True)

    cdm_total = int(sum(cdm_counts.values()))
    tr_rps, cdm_rps = round(n_rows / max(sql_transform_s, 1e-9), 1), round(cdm_total / max(sql_transform_s, 1e-9), 1)
    peak_rss, cur_rss = _peak_rss_mb(), _current_rss_mb()
    print(f"  [4/4 SQL ETL] compile={sql_compile_ms:.3f}ms | transform={sql_transform_s:.3f}s ({tr_rps:,.0f} raw rows/s, {cdm_rps:,.0f} CDM rows/s) | status={status} | CDM={cdm_counts} | peak_rss={peak_rss:.1f}MB", flush=True)
    return {
        "n_rows": n_rows, "status": status, "gen_s": ingest["gen_s"], "bronze_copy_s": ingest["bronze_copy_s"],
        "ingest_total_s": ingest["ingest_total_s"], "copy_rows_per_s": ingest["copy_rows_per_s"],
        "profile_o1_s": profile_o1_s, "agent_heuristic_s": agent_heur_s, "agent_hybrid_s": agent_hyb_s,
        "agent_input_tokens": in_tok, "agent_output_tokens": out_tok, "escalated_cols": esc_cols,
        "system1_backend": sys1, "system2_backend": sys2, "slot_accuracy": slot_acc,
        "sql_compile_ms": sql_compile_ms, "sql_transform_s": sql_transform_s,
        "transform_rows_per_s": tr_rps, "cdm_out_rows_per_s": cdm_rps,
        "cdm_person": int(cdm_counts.get("person", 0)), "cdm_condition_occurrence": int(cdm_counts.get("condition_occurrence", 0)),
        "cdm_measurement": int(cdm_counts.get("measurement", 0)), "cdm_drug_exposure": int(cdm_counts.get("drug_exposure", 0)),
        "cdm_total_rows": cdm_total, "current_rss_mb": cur_rss, "peak_rss_mb": peak_rss,
        "hybrid_error": hybrid_err, "transform_error": transform_err,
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
    print(f"Starting scalability benchmark on '{args.db_name}' | scales={args.scales} | chunk={args.chunk_size:,} | sys1={orch.decision_backend.name} | sys2={orch.llm_backend.name if orch.llm_backend else 'none'}", flush=True)
    bench_engine: Engine | None = None
    results: list[dict] = []
    try:
        bench_engine = _create_isolated_database(args.db_name, statement_timeout_s=args.statement_timeout_s)
        results = [run_scale(bench_engine, orch, n, args.chunk_size, args.seed, args.sample_rows, args.statement_timeout_s) for n in args.scales]
    finally:
        db_dropped = _drop_isolated_database(args.db_name, bench_engine)
        print(f"\n[CLEANUP] Isolated DB '{args.db_name}' dropped={db_dropped}", flush=True)

    out_dir = ROOT / "outputs" / "runs" / "scalability_benchmark"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    csv_path, json_path = out_dir / f"scalability_{stamp}.csv", out_dir / f"scalability_{stamp}.json"
    df = pd.DataFrame(results)
    df.to_csv(csv_path, index=False)
    payload = {"timestamp_utc": stamp, "db_name": args.db_name, "db_dropped": db_dropped, "chunk_size": args.chunk_size, "sample_rows": args.sample_rows, "scales": args.scales, "results": results}
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== SCALABILITY BENCHMARK SUMMARY ===")
    print(df[[c for c in SUMMARY_COLS if c in df.columns]].to_string(index=False))
    print(f"\nSaved CSV:  {csv_path}\nSaved JSON: {json_path}")


if __name__ == "__main__":
    main()
