"""Proposal-only Correction Agent benchmark, Linux/Docker, isolated DB and process per case."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
import threading
import time
import traceback
import uuid

SOURCE_ROOT = Path(__file__).resolve().parents[2]
ROOT = SOURCE_ROOT.parent
sys.path.insert(0, str(SOURCE_ROOT))

from dotenv import load_dotenv
import pandas as pd
from sqlalchemy import create_engine, text
from agent.correction.engine import build_proposals
from agent.correction.llm import CorrectionLLM
from agent.cdm_stub import persist_proposals
from benchmark.correction.fixtures import prepare_fixture, score_proposals
from hf_omop_demo.db import execute_sql_file, get_engine

load_dotenv(ROOT / ".env")


def rss_mb():
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) / 1024
    return 0.0


class Recorder:
    def __init__(self, case_dir):
        self.case_dir, self.stages = case_dir, []

    @contextmanager
    def stage(self, name):
        started_at = datetime.now(timezone.utc).isoformat()
        started, cpu = time.perf_counter(), time.process_time()
        baseline, peak = rss_mb(), [rss_mb()]
        stop = threading.Event()
        def sample():
            while not stop.wait(0.1):
                peak[0] = max(peak[0], rss_mb())
        thread = threading.Thread(target=sample, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()
            row = {"stage": name, "started_at_utc": started_at,
                   "finished_at_utc": datetime.now(timezone.utc).isoformat(),
                   "wall_s": round(time.perf_counter() - started, 6),
                   "worker_cpu_s": round(time.process_time() - cpu, 6),
                   "worker_rss_start_mb": round(baseline, 3),
                   "worker_rss_peak_sampled_mb": round(max(peak[0], rss_mb()), 3)}
            self.stages.append(row)
            pd.DataFrame(self.stages).to_csv(self.case_dir / "stage_metrics.csv", index=False)
            print(json.dumps(row), flush=True)


class MeasuredLLM(CorrectionLLM):
    """Use the production client unchanged; add per-group success/fallback timing."""
    def __init__(self, client):
        super().__init__(client.backend, client.model, client.api_key, client.base_url, client.timeout)
        self.advice_metrics = []

    def advise(self, **kwargs):
        started = time.perf_counter()
        row = {"rule_id": kwargs["rule_id"], "ok": False}
        before = len(self.request_metrics)
        try:
            result = super().advise(**kwargs)
            row.update(ok=True, nonempty_explanation=bool(result.explanation))
            return result
        except Exception as exc:
            row["error_type"] = type(exc).__name__
            raise
        finally:
            row["latency_ms"] = round((time.perf_counter() - started) * 1000, 3)
            self.advice_metrics.append(row)
            for call in self.request_metrics[before:]:
                call["rule_id"] = kwargs["rule_id"]


def write_json(path, value):
    # Atomic replacement so partial runs never look like completed JSON.
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    temporary.replace(path)


def run_case(args):
    case_dir = Path(args.case_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    recorder = Recorder(case_dir)
    db_name = "hf_correction_bench_" + uuid.uuid4().hex[:20]
    admin, engine, created = get_engine("postgres"), None, False
    run_id = str(uuid.uuid4())
    result = {"n_rows": args.n, "n_unit": "total_cdm_rows", "seed": args.seed, "mode": args.mode,
              "target_error_rate": 1 / args.error_period, "status": "FAILED", "db_name": db_name,
              "correction_allow_llm_edits": False, "fixture_version": "correction-v1-9variants-8rules"}
    client = None
    try:
        if args.mode == "rule_llm":
            configured = CorrectionLLM.from_env()
            if configured is None:
                raise ValueError("rule_llm requires configured LLM credentials; no silent offline run")
            client = MeasuredLLM(configured)
        # Explicitly exercise the production default; LLM does not invent cell edits.
        os.environ["CORRECTION_ALLOW_LLM_EDITS"] = "0"
        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{db_name}"')
            created = True
        write_json(case_dir / "database.json", {"db_name": db_name})
        url = admin.url.set(database=db_name)
        engine = create_engine(url, connect_args={"options": "-c statement_timeout=7200000"})
        with recorder.stage("fixture_setup"):
            execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")
            with engine.begin() as conn:
                truth = prepare_fixture(conn, args.n, args.seed, args.error_period, run_id)
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.exec_driver_sql("ANALYZE")
        write_json(case_dir / "ground_truth_manifest.json", truth)
        result.update({k: v for k, v in truth.items() if k != "case_counts"})
        with engine.connect() as conn:
            result["database_size_before_bytes"] = conn.exec_driver_sql("SELECT pg_database_size(current_database())").scalar_one()
            result["postgres_version"] = conn.exec_driver_sql("SHOW server_version").scalar_one()
        gc.collect()
        with recorder.stage("proposal_generation"):
            with engine.connect() as conn:
                proposals = build_proposals(conn, run_id, llm=client)
        with recorder.stage("proposal_persistence"):
            with engine.begin() as conn:
                stored = persist_proposals(conn, run_id, proposals)
        with recorder.stage("oracle_evaluation"):
            quality = score_proposals(proposals, truth, args.seed, args.error_period)
        write_json(case_dir / "quality_metrics.json", quality)
        result.update({k: v for k, v in quality.items() if k not in ("by_rule", "mismatch_samples")})
        generation = next(s for s in recorder.stages if s["stage"] == "proposal_generation")
        persistence = next(s for s in recorder.stages if s["stage"] == "proposal_persistence")
        result.update(proposal_count=len(proposals), stored_proposals=stored,
                      agent_s=generation["wall_s"], persistence_s=persistence["wall_s"],
                      agent_cpu_s=generation["worker_cpu_s"],
                      agent_rss_peak_sampled_mb=generation["worker_rss_peak_sampled_mb"],
                      agent_rss_start_mb=generation["worker_rss_start_mb"],
                      findings_per_s=truth["finding_count"] / generation["wall_s"],
                      operations_per_s=quality["operations"] / generation["wall_s"],
                      llm_backend=client.name if client else "none")
        # Persist only bounded samples, never hundreds of thousands of operations in a report.
        write_json(case_dir / "proposal_samples.json", [
            {"rule_id": p.rule_id, "finding_count": p.finding_count, "affected_rows": p.affected_rows,
             "explanation": p.explanation, "risk": p.risk, "confidence": p.confidence,
             "ops_sample": [
                 {"kind": o.kind, "table": o.table, "record_id": o.record_id, "column": o.column,
                  "old": o.old, "new": o.new} for o in p.ops[:3]]} for p in proposals])
        with engine.connect() as conn:
            result["database_size_after_bytes"] = conn.exec_driver_sql("SELECT pg_database_size(current_database())").scalar_one()
            result["postgres_io"] = dict(conn.exec_driver_sql("""SELECT blks_read,blks_hit,temp_bytes,
                blk_read_time,blk_write_time FROM pg_stat_database WHERE datname=current_database()""").mappings().one())
        result["status"] = "OK" if not client or all(a["ok"] for a in client.advice_metrics) else "DEGRADED"
        result["quality_passed"] = (quality["operation_precision"] == 1 and quality["operation_recall"] == 1
                                    and quality["manual_target_operations"] == 0
                                    and quality["clean_target_operations"] == 0
                                    and stored == len(proposals))
    except Exception as exc:
        # Avoid credentials/URLs and giant SQL parameters in SQLAlchemy exceptions.
        result["error_type"] = type(exc).__name__
        result["error_frames"] = [{"file": Path(f.filename).name, "line": f.lineno, "function": f.name}
                                  for f in traceback.extract_tb(exc.__traceback__)]
        diagnostic = getattr(getattr(exc, "orig", None), "diag", None)
        if diagnostic:
            result["database_error"] = diagnostic.message_primary
        print(f"[FAILED] {type(exc).__name__}", flush=True)
    finally:
        calls = client.request_metrics if client else []
        advice = client.advice_metrics if client else []
        (case_dir / "api_calls.jsonl").write_text("".join(json.dumps(c) + "\n" for c in calls), encoding="utf-8")
        write_json(case_dir / "advice_metrics.json", advice)
        result.update(api_requests=len(calls), api_retries=sum(c["attempt"] > 1 for c in calls),
                      api_failed_requests=sum(c.get("status_code") is None or c["status_code"] >= 400 for c in calls),
                      llm_advice_failures=sum(not a["ok"] for a in advice),
                      input_tokens=sum(c.get("input_tokens") or 0 for c in calls),
                      output_tokens=sum(c.get("output_tokens") or 0 for c in calls),
                      total_tokens=sum(c.get("total_tokens") or 0 for c in calls),
                      token_usage_complete=all(c.get("input_tokens") is not None and c.get("output_tokens") is not None for c in calls),
                      worker_lifetime_peak_rss_mb=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
        if engine:
            engine.dispose()
        result["db_dropped"] = not created
        if created:
            try:
                with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                    conn.exec_driver_sql(f'DROP DATABASE "{db_name}" WITH (FORCE)')
                result["db_dropped"] = True
            except Exception as exc:
                result["cleanup_error_type"] = type(exc).__name__
        admin.dispose()
        write_json(case_dir / "result.json", result)
        print(json.dumps(result), flush=True)
    return 0 if result["status"] == "OK" and result.get("quality_passed") else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scales", nargs="+", type=int, default=[100_000, 1_000_000, 10_000_000])
    ap.add_argument("--seeds", nargs="+", type=int, default=[42, 43, 44])
    ap.add_argument("--modes", nargs="+", choices=["rule_only", "rule_llm"], default=["rule_only", "rule_llm"])
    ap.add_argument("--error-period", type=int, default=20, help="One dirty row per period (20 = 5%%)")
    ap.add_argument("--output-dir", type=Path)
    ap.add_argument("--case-dir", help=argparse.SUPPRESS)
    ap.add_argument("--n", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--seed", type=int, help=argparse.SUPPRESS)
    ap.add_argument("--mode", choices=["rule_only", "rule_llm"], help=argparse.SUPPRESS)
    ap.add_argument("--case-timeout-s", type=int, default=7200)
    args = ap.parse_args()
    if args.error_period < 2 or any(n < 1000 or n > 100_000_000 for n in args.scales) or any(s < 0 or s > 1_000_000 for s in args.seeds):
        ap.error("Require 1000 <= scales <= 100M, 0 <= seeds <= 1M and error-period >= 2")
    if args.case_dir:
        if args.n < 1000 or args.n > 100_000_000 or not 0 <= args.seed <= 1_000_000:
            ap.error("Invalid worker scale/seed")
        raise SystemExit(run_case(args))
    output = args.output_dir or ROOT / "outputs/runs/correction_benchmark" / datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "run_manifest.json", {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(), "scales": args.scales, "seeds": args.seeds,
        "modes": args.modes, "n_unit": "total_cdm_rows", "error_period": args.error_period,
        "python": platform.python_version(), "platform": platform.platform(),
        "fixture_version": "correction-v1-9variants-8rules", "sample_interval_s": 0.1,
        "source_sha256": {str(p.relative_to(SOURCE_ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [Path(__file__), Path(__file__).with_name("fixtures.py"),
                                    SOURCE_ROOT / "agent/correction/engine.py", SOURCE_ROOT / "agent/correction/fixers.py",
                                    SOURCE_ROOT / "agent/correction/llm.py", SOURCE_ROOT / "agent/cdm_stub.py"]},
        "scope": "build_proposals + separate persistence; oracle findings; no DQ/apply/Gold",
        "llm_edits_enabled": False, "quality_scope": "synthetic remediation policy, not clinical accuracy",
        "llm_explanation_quality": "requires human review; not scored automatically"})
    results = []
    for n in args.scales:
        for seed in args.seeds:
            # Alternate paired order to reduce always giving LLM mode the warm host cache.
            modes = args.modes if seed % 2 == 0 else list(reversed(args.modes))
            for mode in modes:
                directory = output / f"n{n}_seed{seed}_{mode}"
                directory.mkdir()
                print(f"[CASE] n={n} seed={seed} mode={mode}", flush=True)
                command = [sys.executable, str(Path(__file__).resolve()), "--case-dir", str(directory),
                           "--n", str(n), "--seed", str(seed), "--mode", mode,
                           "--error-period", str(args.error_period)]
                try:
                    with (directory / "worker.log").open("w", encoding="utf-8") as log:
                        child = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=args.case_timeout_s)
                    path = directory / "result.json"
                    result = json.loads(path.read_text()) if path.exists() else {
                        "n_rows": n, "seed": seed, "mode": mode, "status": "CRASHED", "exit_code": child.returncode}
                except subprocess.TimeoutExpired:
                    result = {"n_rows": n, "seed": seed, "mode": mode, "status": "TIMEOUT"}
                # A killed worker cannot execute its finally block. Clean up ONLY
                # the random database recorded by that case, never a user database.
                db_record = directory / "database.json"
                if db_record.exists() and not result.get("db_dropped"):
                    import re
                    name = json.loads(db_record.read_text())["db_name"]
                    if not re.fullmatch(r"hf_correction_bench_[0-9a-f]{20}", name):
                        raise ValueError("Invalid benchmark database name")
                    admin = get_engine("postgres")
                    try:
                        with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
                        result["db_dropped"] = True
                    finally:
                        admin.dispose()
                results.append(result)
                write_json(output / "details.json", results)
                # Keep nested truth/IO in JSON, flat metrics in CSV.
                pd.DataFrame([{k: v for k, v in r.items() if not isinstance(v, (dict, list))} for r in results]).to_csv(output / "summary.csv", index=False)
                print(json.dumps({k: result.get(k) for k in ("n_rows", "seed", "mode", "status", "agent_s", "operation_precision", "operation_recall", "input_tokens")}), flush=True)
    flat = pd.DataFrame(results)
    aggregate = []
    for (n, mode), group in flat.groupby(["n_rows", "mode"]):
        successful = group[group["status"] == "OK"]
        row = {"n_rows": int(n), "mode": mode, "attempted_cases": len(group), "completed_cases": len(successful)}
        for column in ("agent_s", "persistence_s", "agent_cpu_s", "agent_rss_peak_sampled_mb",
                       "findings_per_s", "operations_per_s", "operation_precision", "operation_recall",
                       "manual_abstention_rate", "input_tokens", "output_tokens", "total_tokens"):
            if column in successful and successful[column].notna().any():
                for statistic in ("median", "min", "max"):
                    row[f"{column}_{statistic}"] = float(getattr(successful[column], statistic)())
        aggregate.append(row)
    pd.DataFrame(aggregate).to_csv(output / "aggregate.csv", index=False)
    print(f"Saved: {output}", flush=True)
    if any(r["status"] != "OK" or not r.get("quality_passed") for r in results):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
