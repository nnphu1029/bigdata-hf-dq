"""Run the local Bronze-to-Gold pipeline at a controlled source record count."""
from __future__ import annotations

import argparse
import io
import json
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import numpy as np
import pandas as pd
from sqlalchemy import text

from agent.cdm_stub import create_proposals
from agent.correction import apply_proposal
from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from benchmark.harmonization.eval_scalability import (
    _create_isolated_database,
    _drop_isolated_database,
    _peak_rss_mb,
    _reset_schemas,
)
from hf_omop_demo import gold, pipeline
from hf_omop_demo.bronze_etl import normalize_from_mapping
from hf_omop_demo.config_loader import load_configuration


COLUMNS = (
    "ma_ban_ghi", "ma_bn", "gioi_tinh", "nam_sinh", "ngay_nhap_vien",
    "lvef_pct", "lvef_range_low", "lvef_range_high", "ma_icd10", "ma_thuoc",
)
TABLE = "bronze.raw_source"
BATCH_ROWS = 50_000
PROFILE_SAMPLE = 1_000
GOLD_THRESHOLD = 90
CORRECTION_RULE = "MEASUREMENT_RANGE_ORDER"
DATES = tuple((start + timedelta(days=day)).isoformat()
              for start in (date(2025, 2, 1), date(2026, 2, 1)) for day in range(10))


def source_chunk(start, count, flip_every=20):
    row = np.arange(start, start + count)
    person, offset = np.divmod(row, 100)
    measured = offset < 20
    flipped = (offset == 10) & (person % flip_every == 0)
    return pd.DataFrame({
        "ma_ban_ghi": [f"R{i:08d}" for i in row],
        "ma_bn": [f"{i % 3}P{i:08d}" for i in person],
        "gioi_tinh": np.where(person % 2 == 0, "Nam", "Nu"),
        "nam_sinh": 1950 + person % 35,
        "ngay_nhap_vien": np.where(measured, np.asarray(DATES)[offset % 20], ""),
        "lvef_pct": np.where(measured, 37 + (person + offset % 10) % 23, np.nan),
        "lvef_range_low": np.where(measured, np.where(flipped, 80, 20), np.nan),
        "lvef_range_high": np.where(measured, np.where(flipped, 20, 80), np.nan),
        "ma_icd10": np.where(offset == 0, "I50.9", ""),
        "ma_thuoc": np.where(offset == 10, "DEMO_DRUG_1", ""),
    }, columns=COLUMNS)


def ingest(engine, rows, flip_every):
    column_types = ", ".join(f"{col} TEXT" for col in COLUMNS)
    generation_s = copy_s = 0.0
    conn = engine.raw_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(f"CREATE TABLE {TABLE} ({column_types})")
            for start in range(0, rows, BATCH_ROWS):
                tick = perf_counter()
                frame = source_chunk(start, min(BATCH_ROWS, rows - start), flip_every)
                generation_s += perf_counter() - tick
                tick = perf_counter()
                with io.StringIO() as buf:
                    frame.to_csv(buf, index=False, header=False, na_rep=r"\N")
                    buf.seek(0)
                    cursor.copy_expert(f"""COPY {TABLE} FROM STDIN WITH (FORMAT csv, NULL '\\N')""", buf)
                copy_s += perf_counter() - tick
                if (start + len(frame)) % 1_000_000 == 0:
                    print(f"  prepared and copied {start + len(frame):,} rows", flush=True)
        tick = perf_counter()
        conn.commit()
        copy_s += perf_counter() - tick
    finally:
        conn.close()
    return {"source_generation_s": generation_s, "serialize_copy_commit_s": copy_s}


def create_agent_proposals(engine, run):
    with engine.begin() as conn:
        return create_proposals(conn, run["run_id"], llm=False)


def apply_range_proposals(engine, run):
    with engine.connect() as conn:
        groups = conn.execute(text("""
            SELECT p.group_id FROM analytics.cdm_proposal p
            JOIN analytics.issue_group g USING (run_id, group_id)
            WHERE p.run_id = :run_id AND g.rule_id = :rule AND p.ops_json IS NOT NULL
            ORDER BY p.group_id
        """), {"run_id": run["run_id"], "rule": CORRECTION_RULE}).scalars().all()
    if not groups:
        raise RuntimeError("Controlled range inversion should yield an executable proposal")
    operations = 0
    for group in groups:
        result = apply_proposal(engine, run["run_id"], group, "synthetic-benchmark")
        if not result.ok:
            raise RuntimeError(result.message)
        operations += result.changed
    return operations


def run(engine, rows, output, flip_every=20):
    record = {"source_rows": rows, "status": "running", "python_peak_rss_mb": None,
              "threshold": GOLD_THRESHOLD, "sample_size": PROFILE_SAMPLE,
              "flip_every": flip_every, "stages": {}}
    stages = record["stages"]

    def save():
        record["python_peak_rss_mb"] = _peak_rss_mb()
        temp = output.with_suffix(".tmp")
        temp.write_text(json.dumps(record, indent=2, default=str) + "\n", encoding="utf-8")
        temp.replace(output)

    def timed(name, fn, *args):
        record["stage"] = name
        save()
        print(f"[{rows:,}] {name}", flush=True)
        tick = perf_counter()
        result = fn(*args)
        stages[name] = round(perf_counter() - tick, 6)
        print(f"  {stages[name]:.3f} s", flush=True)
        save()
        return result

    orch = create_orchestrator_from_env(decision_backend_name="heuristic", llm_backend_name="none")
    started = perf_counter()
    try:
        with engine.connect() as conn:
            record["postgres_version"] = conn.exec_driver_sql("SHOW server_version").scalar_one()
        _reset_schemas(engine)
        load_configuration(engine)
        started = perf_counter()
        record["ingestion"] = timed("bronze", ingest, engine, rows, flip_every)
        profile = timed("profile", lambda: profile_bronze_table(
            engine, table=TABLE, source_name=f"e2e_{rows}", sample_rows=PROFILE_SAMPLE))
        mapping = timed("harmonization_agent", lambda: orch.propose_mapping(
            profile, mode="heuristic", source_table=TABLE))
        record["silver"] = timed("silver", lambda: normalize_from_mapping(mapping, engine, reviewer="synthetic-benchmark"))
        with engine.connect() as conn:
            revision = gold.demo_revision(conn)
        def detect():
            return pipeline.run_pipeline(engine, demo_revision=revision, report=lambda msg: print(msg, flush=True))

        initial = timed("detection", detect)
        record["initial_dq"] = {"issues": initial["total_issues"], "stages": initial["stage_durations_s"]}
        record["proposal_count"] = timed("correction_agent", create_agent_proposals, engine, initial)
        record["applied_operations"] = timed("apply", apply_range_proposals, engine, initial)
        final = timed("recheck", detect)
        record["final_dq"] = {"issues": final["total_issues"], "stages": final["stage_durations_s"]}
        record["final_proposal_count"] = timed("recheck_proposals", create_agent_proposals, engine, final)

        def assess_and_publish():
            with engine.connect() as conn:
                gate = gold.assess(conn, GOLD_THRESHOLD)
            record["gold_gate"] = gate
            if not gate or not gate["passed"]:
                return False
            gold.publish(engine, final["run_id"], GOLD_THRESHOLD)
            return True

        published = timed("gold", assess_and_publish)
        record["status"] = "complete" if published else "gold_blocked"
        if published:
            with engine.connect() as conn:
                record["gold_rows"] = {
                    table: conn.exec_driver_sql(f"SELECT count(*) FROM gold.omop_{table}").scalar_one()
                    for table in record["silver"]
                }
    except Exception as error:
        record["status"] = "failed"
        record["error"] = {"type": type(error).__name__, "message": str(error).splitlines()[0][:300]}
        raise
    finally:
        record["elapsed_s"] = round(perf_counter() - started, 6)
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, choices=(10_000, 100_000, 1_000_000, 10_000_000), required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--statement-timeout", type=int, default=600)
    parser.add_argument("--flip-every", type=int, choices=(2, 20), default=20,
                        help="Invert one measurement's bounds in every N patients.")
    args = parser.parse_args()
    output = args.output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    database = "hf_e2e_bench_" + uuid4().hex
    engine = _create_isolated_database(database, statement_timeout_s=args.statement_timeout)
    try:
        with TemporaryDirectory(prefix="hf-e2e-artifacts-") as tmp, patch.object(pipeline, "ROOT", Path(tmp)):
            run(engine, args.rows, output, args.flip_every)
    finally:
        _drop_isolated_database(database, engine)


if __name__ == "__main__":
    main()
