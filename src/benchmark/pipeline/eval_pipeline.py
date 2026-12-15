"""SRS benchmark phases; each phase is an explicit operator action in the Docker launcher."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import traceback
import uuid
from unittest.mock import patch

SOURCE_ROOT = Path(__file__).resolve().parents[2]
ROOT = SOURCE_ROOT.parent
sys.path.insert(0, str(SOURCE_ROOT))

import numpy as np
import pandas as pd
from sqlalchemy import text, event
from agent.correction.engine import build_proposals
from agent.correction.executor import apply_proposal
from agent.cdm_stub import persist_proposals
from agent.harmonizer.models import MappingSpec
from agent.harmonizer.catalog import normalize_ascii_unit
from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from agent.harmonizer.sql_compiler import dry_run_preview, validate_mapping_spec, get_bronze_columns
from benchmark.correction.eval_correction import Recorder, MeasuredLLM, write_json
from agent.correction.llm import CorrectionLLM
from benchmark.harmonization.eval_scalability import generate_vn_hospital_chunk, VN_COLUMNS, VN_GT_SLOTS
from benchmark.pipeline.requirements import baseline_checks, assess_performance
from benchmark.pipeline.checkpoints import checkpointed_call, read_progress, memory_summary, completed_dq_metrics
from benchmark.pipeline.positive_fixture import positive_chunk, dates, build_oracle, expected_ops, verify_clean, fixture_manifest, equivalent_fixture_unit
from hf_omop_demo import pipeline, gold
from hf_omop_demo.bronze_etl import normalize_from_mapping
from hf_omop_demo.db import execute_sql_file, get_engine
from hf_omop_demo.schema_spec import SCHEMA_SPEC
from hf_omop_demo.settings import DQSettings


class Run:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "state.json"
        self.state = json.loads(self.path.read_text()) if self.path.exists() else {"checks": baseline_checks(), "metrics": {}}
        self.recorder = Recorder(self.directory)
        stages = self.directory / "stage_metrics.csv"
        if stages.exists():
            self.recorder.stages = pd.read_csv(stages).to_dict("records")

    def save(self):
        write_json(self.path, self.state)

    def check(self, key, status, evidence):
        self.state["checks"][key] = {"status": status, "evidence": evidence}

    def engine(self):
        name = self.state["db_name"]
        if not re.fullmatch(r"hf_pipeline_bench_[0-9a-f]{20}", name):
            raise ValueError("Refusing a non-benchmark database")
        engine = get_engine(name)
        @event.listens_for(engine, "connect")
        def configure_timeout(dbapi_connection, _):
            with dbapi_connection.cursor() as cur:
                cur.execute("SET statement_timeout='2h'")
            dbapi_connection.commit()
        return engine

    def duration(self, name):
        return float(next(s["wall_s"] for s in self.recorder.stages if s["stage"] == name))

    def report(self):
        metrics = self.state["metrics"]
        metrics.update(memory_summary(self.recorder.stages, self.state.get("outcome"),
            self.directory.parent / "container_resources.jsonl", self.state.get("n"), self.state.get("error")))
        dq_progress = {suffix: read_progress(self.directory / f"dq_progress_{suffix}.json") for suffix in ("initial", "recheck")}
        for key, value in completed_dq_metrics(dq_progress["initial"]).items():
            metrics.setdefault(key, value)
        self.save()
        performance = assess_performance(self.state.get("n", 0), metrics)
        rows = [{"id": key, **value} for key, value in self.state["checks"].items()]
        pd.DataFrame(rows).to_csv(self.directory / "functional_checks.csv", index=False)
        pd.DataFrame(performance).to_csv(self.directory / "performance_checks.csv", index=False)
        payload = {"n_bronze_rows": self.state.get("n"), "outcome": self.state.get("outcome", "IN_PROGRESS"),
                   "metrics": metrics, "performance": performance, "checks": self.state["checks"],
                   "error": self.state.get("error"), "human_decisions": self.state.get("human_decisions", []),
                   "scenario": self.state.get("scenario", "exploratory"),
                   "review_mode": self.state.get("review_mode", "manual"),
                   "db_dropped": self.state.get("db_dropped", False),
                   "dq_progress": dq_progress,
                   "scope": "synthetic single batch; correction oracle only for gold_positive; no global AI detection accuracy claim"}
        write_json(self.directory / "report.json", payload)
        lines = ["=== COPY THIS REPORT FOR ANALYSIS ===", f"N_BRONZE={self.state.get('n')} OUTCOME={payload['outcome']}",
                 f"SCENARIO={payload['scenario']} REVIEW_MODE={payload['review_mode']}",
                 "Reference SRS: 4 vCPU / 16 GB RAM. Read environment.json to qualify PASS/FAIL.",
                 "Machine timings exclude fixture generation, operator waiting and verification probes."]
        lines += [f"METRIC {k}={json.dumps(v, ensure_ascii=False)}" for k, v in metrics.items()]
        lines += [f"PERF {r['id']} {r['status']} value={r['value']} target={r['target']}" for r in performance]
        lines += [f"CHECK {r['id']} {r['status']} {r['evidence']}" for r in rows]
        for suffix, progress in dq_progress.items():
            if progress:
                lines.append(f"DQ_CHECKPOINT {suffix} " + json.dumps(progress, ensure_ascii=False))
        if payload["error"]:
            lines.append("ERROR " + json.dumps(payload["error"]))
        lines.append("=== END REPORT ===")
        (self.directory / "analysis.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def ingest(run, args):
    if run.path.exists():
        raise ValueError("Case already initialized; choose a new case directory")
    state = run.state
    state.update(n=args.n, seed=args.seed, threshold=args.gold_threshold, offline=args.offline,
                 reviewer=args.reviewer, db_name="hf_pipeline_bench_" + uuid.uuid4().hex[:20],
                 scenario=args.scenario, review_mode="delegated_synthetic_oracle" if args.synthetic_review else "manual",
                 started_at_utc=datetime.now(timezone.utc).isoformat(), outcome="PREPARING")
    state["source_hashes"] = {str(p.relative_to(SOURCE_ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in [Path(__file__), Path(__file__).with_name("requirements.py"), Path(__file__).with_name("positive_fixture.py"),
                                        SOURCE_ROOT / "hf_omop_demo/pipeline.py", SOURCE_ROOT / "hf_omop_demo/gold.py"]}
    run.save()
    admin = get_engine("postgres")
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f'CREATE DATABASE "{state["db_name"]}"')
    admin.dispose()
    engine = run.engine()
    execute_sql_file(engine, SOURCE_ROOT / "sql/00_schema.sql")
    filename = run.directory / "source.csv"
    with run.recorder.stage("source_generation"):
        rng, settings = np.random.default_rng(args.seed), DQSettings.from_env()
        if args.scenario == "gold_positive":
            state["fixture_manifest"] = fixture_manifest(args.n, args.seed, settings)
            write_json(run.directory / "fixture_manifest.json", state["fixture_manifest"])
        with filename.open("w", newline="", encoding="utf-8") as stream:
            for start in range(0, args.n, args.chunk_size):
                frame = (positive_chunk(start, min(args.chunk_size, args.n-start), args.seed, settings)
                         if args.scenario == "gold_positive" else
                         generate_vn_hospital_chunk(start, min(args.chunk_size, args.n-start), rng, settings))
                frame.to_csv(stream, index=False, header=start == 0, na_rep="\\N")
        with filename.open("rb") as stream:
            state["source_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
    state["bronze_started_at_utc"] = datetime.now(timezone.utc).isoformat()
    run.save()
    with run.recorder.stage("bronze_load"):
        raw = engine.raw_connection()
        try:
            cur = raw.cursor()
            cur.execute("CREATE SCHEMA bronze")
            cur.execute('CREATE TABLE bronze.raw_source (' + ','.join(f'"{c}" TEXT' for c in VN_COLUMNS) + ')')
            with filename.open(encoding="utf-8") as stream:
                cur.copy_expert("COPY bronze.raw_source FROM STDIN WITH (FORMAT csv, HEADER true, NULL '\\N')", stream)
            raw.commit()
        finally:
            raw.close()
    state["metrics"]["bronze_rows_per_s"] = args.n / run.duration("bronze_load")
    with engine.connect() as conn:
        count = conn.exec_driver_sql("SELECT count(*) FROM bronze.raw_source").scalar_one()
        types = conn.exec_driver_sql("SELECT DISTINCT data_type FROM information_schema.columns WHERE table_schema='bronze' AND table_name='raw_source'").scalars().all()
    run.check("FR-ING-01", "PARTIAL" if count == args.n and types == ["text"] else "FAIL",
              f"Streaming CSV COPY: {count} rows, types={types}. JSONL/arbitrary schemas not tested; this bypasses the UI file reader.")
    with run.recorder.stage("bronze_profile"):
        profile = profile_bronze_table(engine, source_name="srs_benchmark", sample_rows=1000)
    run.check("FR-ING-02", "PASS" if profile.sample_size <= 1000 else "FAIL",
              f"sample={profile.sample_size}; reported rows={profile.row_count}; COUNT(*) remains a full-table count")
    write_json(run.directory / "profile.json", profile.model_dump())
    orch = create_orchestrator_from_env(decision_backend_name="heuristic" if args.offline else None,
                                        llm_backend_name="none" if args.offline else None)
    with run.recorder.stage("mapping_proposal"):
        spec = orch.propose_mapping(profile, mode="heuristic" if args.offline else "hybrid", source_table="bronze.raw_source")
    state["mapping_metrics"] = spec.metrics.model_dump()
    state["metrics"].update(mapping_input_tokens=spec.metrics.input_tokens, mapping_output_tokens=spec.metrics.output_tokens,
                              mapping_system1_backend=spec.metrics.system1_backend, mapping_system2_backend=spec.metrics.system2_backend)
    write_json(run.directory / "mapping.json", spec.model_dump())
    run.check("FR-ING-03", "PARTIAL", "Mapping produced; selective escalation/assignment optimality not exhaustively tested. See mapping.json.")
    with run.recorder.stage("mapping_dry_run"):
        preview = dry_run_preview(engine, spec)
    write_json(run.directory / "mapping_preview_counts.json", preview["counts"])
    for table, frame in preview["previews"].items():
        frame.to_csv(run.directory / f"mapping_preview_{table}.csv", index=False)
    with engine.connect() as conn:
        untouched = all(conn.exec_driver_sql(f"SELECT count(*) FROM cdm.{t}").scalar_one() == 0 for t in SCHEMA_SPEC)
    state["dry_run_isolated"] = untouched
    state["outcome"] = "WAIT_MAPPING_REVIEW"
    run.check("FR-ING-04", "PARTIAL" if untouched else "FAIL", "Dry-run generated previews; CDM empty after preview. Await explicit mapping approval.")
    run.save()
    print("Mapping preview (edit mapping.json on host before approval if necessary):", flush=True)
    for m in spec.mappings:
        print(f"  {m.source_column:30s} -> {m.semantic_slot:30s} confidence={m.confidence:.3f} unit={m.unit} date={m.date_format}", flush=True)
    engine.dispose()


def dq_and_propose(run, engine, suffix):
    progress_file = run.directory / f"dq_progress_{suffix}.json"
    def instrument(stage, original):
        def measured(*args, **kwargs):
            return checkpointed_call(progress_file, stage, original, *args, **kwargs)
        return measured
    def progress_report(line):
        print(line, flush=True)
        # Save schema/profile completion before later phases can be OOM-killed.
        if str(line).startswith("[1/5]") and "Hoàn tất" in str(line):
            run.check("FR-ING-05", "PARTIAL", "Production schema gate passed; negative schema cases not tested.")
            run.check("FR-DET-01", "PASS", "Production profiling and field-completeness export completed.")
            run.save()
    with run.recorder.stage(f"dq_{suffix}"):
        # Redirect artifacts only. Execute the production pipeline and all rules unchanged.
        with ExitStack() as stack:
            stack.enter_context(patch.object(pipeline, "ROOT", run.directory / "dq_artifacts"))
            for attribute, stage in (("run_custom_sql", "sql_rules"), ("run_phase2", "feature_preparation"),
                                     ("run_phase3", "anomaly_models")):
                stack.enter_context(patch.object(pipeline, attribute, instrument(stage, getattr(pipeline, attribute))))
            with engine.connect() as conn:
                revision = gold.demo_revision(conn)
            summary = pipeline.run_pipeline(engine, demo_revision=revision, report=progress_report)
    configured = None if run.state["offline"] else CorrectionLLM.from_env()
    client = MeasuredLLM(configured) if configured else None
    with run.recorder.stage(f"proposal_{suffix}"):
        with engine.connect() as conn:
            proposals = build_proposals(conn, summary["run_id"], llm=client)
    with run.recorder.stage(f"persist_{suffix}"):
        with engine.begin() as conn:
            persist_proposals(conn, summary["run_id"], proposals)
    calls = client.request_metrics if client else []
    write_json(run.directory / f"api_calls_{suffix}.json", calls)
    write_json(run.directory / f"llm_advice_{suffix}.json", client.advice_metrics if client else [])
    write_json(run.directory / f"dq_summary_{suffix}.json", summary)
    run.state["latest_run_id"] = summary["run_id"]
    total = sum(p.finding_count for p in proposals)
    covered = sum(p.finding_count for p in proposals if p.ops)
    run.state["metrics"].update({f"issues_{suffix}": summary["total_issues"],
        f"groups_{suffix}": summary["issue_groups"], f"group_findings_with_ops_ratio_{suffix}": covered / total if total else None,
        f"group_findings_manual_ratio_{suffix}": (total-covered) / total if total else None,
        f"llm_input_tokens_{suffix}": sum(c.get("input_tokens") or 0 for c in calls),
        f"llm_output_tokens_{suffix}": sum(c.get("output_tokens") or 0 for c in calls),
        f"llm_usage_complete_{suffix}": all(c.get("input_tokens") is not None and c.get("output_tokens") is not None for c in calls),
        f"llm_advice_failures_{suffix}": sum(not a["ok"] for a in client.advice_metrics) if client else 0})
    run.state["metrics"][f"correction_backend_{suffix}"] = client.name if client else "none"
    return summary, proposals


def require_synthetic_authorization(run, args):
    if not args.synthetic_review or run.state.get("scenario") != "gold_positive" or run.state.get("review_mode") != "delegated_synthetic_oracle":
        raise ValueError("Delegated review is restricted to explicitly authorized gold_positive synthetic fixtures")


def approve_mapping(run, args):
    require_synthetic_authorization(run, args)
    if run.state["outcome"] != "WAIT_MAPPING_REVIEW":
        raise ValueError("Not waiting for mapping review")
    spec = MappingSpec.model_validate_json((run.directory / "mapping.json").read_text(encoding="utf-8-sig"))
    units = {"meas_lvef":"%", "meas_bnp":"pg/mL", "meas_nt_probnp":"pg/mL", "meas_creatinine":"mg/dL",
             "meas_potassium":"mmol/L", "meas_heart_rate":"/min", "meas_systolic_bp":"mmHg", "meas_diastolic_bp":"mmHg"}
    date_slots = {"event_date", "condition_end_date", "drug_start_date", "drug_end_date"}
    if {m.source_column for m in spec.mappings} != set(VN_GT_SLOTS) or len(spec.mappings) != len(VN_GT_SLOTS):
        raise ValueError("Mapping source-column coverage differs from fixture")
    for m in spec.mappings:
        if m.semantic_slot != VN_GT_SLOTS[m.source_column]:
            raise ValueError("Mapping semantic slot differs from fixture")
        if m.semantic_slot in units and not equivalent_fixture_unit(m.semantic_slot, m.unit, units[m.semantic_slot]):
            raise ValueError("Mapping unit differs from fixture")
        if m.semantic_slot in date_slots and m.date_format != "DD/MM/YYYY":
            raise ValueError("Mapping date format differs from fixture")
        if m.semantic_slot == "gender" and m.gender_map != "NAM_NU":
            raise ValueError("Mapping gender encoding differs from fixture")
    run.state["synthetic_mapping_approved_sha256"] = hashlib.sha256((run.directory / "mapping.json").read_bytes()).hexdigest()
    run.save()


def approve_corrections(run, args):
    require_synthetic_authorization(run, args)
    if run.state["outcome"] != "WAIT_CORRECTION_REVIEW":
        raise ValueError("Not waiting for correction review")
    engine = run.engine()
    with engine.connect() as conn:
        allowed = expected_ops(conn)
    selected, seen = [], set()
    groups = json.loads((run.directory / "review_groups.json").read_text())
    for group in groups:
        ops = json.loads((run.directory / group["ops_file"]).read_text())
        if not ops:
            continue
        for op in ops:
            item = (op["table"],op["record_id"],op["column"],op["old"],op["new"])
            if op["kind"] != "update" or item not in allowed or item in seen:
                raise ValueError("Refusing proposal operation outside the independent synthetic oracle")
            seen.add(item)
        selected.append(group["group_id"])
    if not allowed or seen != allowed:
        raise ValueError("Proposals do not cover the complete expected repair set")
    write_json(run.directory / "approval.json", {"group_ids": selected, "reviewer": args.reviewer,
        "reason": "User-delegated synthetic benchmark review: every old/new operation matches independently labelled clean values",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(), "review_mode": "delegated_synthetic_oracle",
        "verified_operations": len(seen)})
    engine.dispose()


def propose(run, args):
    if run.state["outcome"] != "WAIT_MAPPING_REVIEW":
        raise ValueError("Not waiting for mapping approval")
    if run.state.get("review_mode") == "delegated_synthetic_oracle":
        require_synthetic_authorization(run, args)
        actual_hash = hashlib.sha256((run.directory / "mapping.json").read_bytes()).hexdigest()
        if actual_hash != run.state.get("synthetic_mapping_approved_sha256"):
            raise ValueError("Mapping changed after delegated verification")
    run.state.setdefault("human_decisions", []).append({"action": "approve_mapping", "reviewer": args.reviewer,
        "review_mode": run.state.get("review_mode", "manual"),
        "timestamp_utc": datetime.now(timezone.utc).isoformat()})
    engine = run.engine()
    spec = MappingSpec.model_validate_json((run.directory / "mapping.json").read_text(encoding="utf-8-sig"))
    errors = validate_mapping_spec(spec, get_bronze_columns(engine))
    if errors:
        raise ValueError("Invalid reviewed mapping")
    with run.recorder.stage("bronze_to_cdm"):
        counts = normalize_from_mapping(spec, engine, reviewer=args.reviewer)
    run.state["metrics"]["cdm_counts"] = counts
    run.save()
    if run.state.get("scenario") == "gold_positive":
        with run.recorder.stage("oracle_prepare"):
            with engine.begin() as conn:
                run.state["oracle_expected_operations"] = build_oracle(conn, run.state["seed"], dates(DQSettings.from_env())[1])
                if run.state["oracle_expected_operations"] != run.state["fixture_manifest"]["expected_operations"]:
                    raise ValueError("Mapped CDM repair targets differ from independently generated source labels")
        run.save()
    run.check("FR-ING-04", "PARTIAL", "Operator approved mapping; isolated preview + SQL ETL completed. Arbitrary malformed-value preservation not exhaustively tested.")
    run.save()
    summary, proposals = dq_and_propose(run, engine, "initial")
    durations = summary["stage_durations_s"]
    run.state["metrics"].update(sql_rules_s=durations["sql_rules_s"], anomaly_models_s=durations["phase3_s"],
        anomaly_with_preparation_s=durations["phase2_s"] + durations["phase3_s"])
    before_proposals = {"bronze_load", "bronze_profile", "mapping_proposal", "mapping_dry_run", "bronze_to_cdm", "dq_initial", "proposal_initial", "persist_initial"}
    run.state["metrics"]["machine_to_proposals_s"] = sum(float(s["wall_s"]) for s in run.recorder.stages if s["stage"] in before_proposals)
    run.state["metrics"]["wall_bronze_to_proposals_s"] = (datetime.now(timezone.utc)-datetime.fromisoformat(run.state["bronze_started_at_utc"])).total_seconds()
    with engine.connect() as conn:
        run.state["gate_before_corrections"] = gold.assess(conn, run.state["threshold"])
    write_json(run.directory / "gate_before_corrections.json", run.state["gate_before_corrections"])
    run.check("FR-ING-05", "PARTIAL", "Production schema gate passed; negative schema cases not tested in this run.")
    run.check("FR-DET-01", "PASS", "Production profiling completed; field completeness saved as Parquet.")
    rules = len(summary["enabled_rules"])
    run.check("FR-DET-02", "PARTIAL" if rules == 33 else "FAIL", f"Executed {rules}/33 SQL rules; read-only invariants not independently proven.")
    run.check("FR-DET-03", "PARTIAL", "Production unit normalization completed; concept/source precedence not tested with dedicated conflicting fixtures.")
    model = summary["model_summary"]
    run.check("FR-DET-04", "PARTIAL" if model["isolation_forest_status"] != "COMPLETED" else "PASS", str(model))
    run.check("FR-DET-05", "PASS", "Production normalization/grouping/persistence and Parquet/JSONL exports completed.")
    run.check("FR-COR-01", "PASS" if len(proposals) == summary["issue_groups"] else "FAIL", f"{len(proposals)} proposals / {summary['issue_groups']} groups; manual proposals allowed.")
    run.check("FR-COR-02", "PARTIAL", "LLM edits disabled; deterministic/manual production paths used; no clinical accuracy oracle.")
    run.check("NFR-OPS-03", "PARTIAL", "Observed backend selected by config; failover/provider-switch scenarios not tested.")
    run.check("NFR-OPS-04", "PASS", "Run IDs, per-stage artifacts, summaries and history persisted.")
    groups = []
    ops_dir = run.directory / "review_ops"
    ops_dir.mkdir(exist_ok=True)
    for p in proposals:
        filename = ops_dir / f"{p.group_id}.json"
        filename.write_text(p.ops_json(), encoding="utf-8")
        groups.append({"group_id": p.group_id, "rule_id": p.rule_id, "risk": p.risk, "confidence": p.confidence,
                       "finding_count": p.finding_count, "operation_count": len(p.ops), "affected_rows": p.affected_rows,
                       "explanation": p.explanation, "ops_file": str(filename.relative_to(run.directory)),
                       "preview": [asdict(o) for o in p.ops[:3]]})
    write_json(run.directory / "review_groups.json", groups)
    run.state["outcome"] = "WAIT_CORRECTION_REVIEW"
    run.save()
    engine.dispose()


def review(run, args):
    if run.state["outcome"] != "WAIT_CORRECTION_REVIEW":
        raise ValueError("Not waiting for correction approval")
    approval = json.loads((run.directory / "approval.json").read_text(encoding="utf-8-sig"))
    if run.state.get("review_mode") == "delegated_synthetic_oracle":
        require_synthetic_authorization(run, args)
    ids = approval["group_ids"]
    groups = json.loads((run.directory / "review_groups.json").read_text())
    allowed = {g["group_id"] for g in groups if g["operation_count"]}
    if len(ids) != len(set(ids)) or not set(ids) <= allowed or not approval["reviewer"].strip():
        raise ValueError("Invalid approval IDs or reviewer")
    if ids and len(approval["reason"].strip()) < 8:
        raise ValueError("Approval reason must contain at least 8 characters")
    run.state.setdefault("human_decisions", []).append(approval)
    engine = run.engine()
    results = []
    with run.recorder.stage("apply_reviewed_corrections"):
        for gid in ids:
            applied = apply_proposal(engine, run.state["latest_run_id"], gid, approval["reviewer"], approval["reason"])
            results.append({"group_id": gid, **asdict(applied)})
            print(f"APPLY {gid} ok={applied.ok} changed={applied.changed}", flush=True)
    write_json(run.directory / "apply_results.json", results)
    changed = sum(r["changed"] for r in results)
    run.state["metrics"]["applied_cells_or_rows"] = changed
    if changed:
        with engine.connect() as conn:
            stale_gate = gold.assess(conn, run.state["threshold"])
        run.check("FR-GLD-02:stale_dq", "PASS" if stale_gate is None else "FAIL", "Gate checked immediately after applied corrections, before DQ rerun.")
        dq_and_propose(run, engine, "recheck")
        run.check("FR-GLD-01", "PASS", "Production DQ rerun after operator-approved changes completed.")
        run.check("FR-COR-04", "PARTIAL", "Only explicit group IDs applied; transaction/stale-guard fault injection not tested.")
        run.check("FR-COR-05", "PARTIAL", "Production executor wrote ledger; rollback/append-only fault injection not tested.")
    if run.state.get("scenario") == "gold_positive":
        with run.recorder.stage("verify_clean_records"):
            with engine.connect() as conn:
                clean_result = verify_clean(conn)
        write_json(run.directory / "correction_quality.json", clean_result)
        run.state["metrics"].update(clean_result)
        accuracy = clean_result["record_correction_accuracy"]
        run.check("AI-CORRECTION-ACCURACY", "PASS" if accuracy is not None and accuracy >= 0.85 else "FAIL",
                  f"Whole-row clean-value match for {clean_result['target_records']} injected range/duration targets only: {accuracy}")
        run.check("AI-REGRESSION", "PASS" if clean_result["clean_records_damaged"] == 0 and clean_result["unexpected_records"] == 0 else "FAIL",
                  f"All untouched CDM rows hashed against pre-correction baseline: {clean_result['clean_records_damaged']} damaged")
    with run.recorder.stage("gold_gate"):
        with engine.connect() as conn:
            gate = gold.assess(conn, run.state["threshold"])
    write_json(run.directory / "gate.json", gate)
    run.state["gate"] = gate
    run.check("FR-COR-03", "PARTIAL", "Terminal samples and full old/new JSON supplied; web side-by-side UI not tested.")
    run.check("FR-GLD-02", "PARTIAL", f"Production gate assessed at configured threshold={run.state['threshold']}%; all negative cases not tested.")
    run.state["outcome"] = "WAIT_PUBLISH_REVIEW" if gate and gate["passed"] else "GOLD_BLOCKED"
    run.save()
    engine.dispose()


def publish(run, args):
    if run.state["outcome"] != "WAIT_PUBLISH_REVIEW":
        raise ValueError("Gold is not eligible for publication")
    engine = run.engine()
    if run.state.get("review_mode") == "delegated_synthetic_oracle":
        require_synthetic_authorization(run, args)
        quality = run.state["metrics"]
        if quality.get("record_correction_accuracy") != 1 or quality.get("clean_records_damaged") != 0 or quality.get("unexpected_records") != 0:
            raise ValueError("Refusing delegated publication after a synthetic oracle mismatch")
    run.state.setdefault("human_decisions", []).append({"action": "publish_gold", "reviewer": args.reviewer,
        "review_mode": run.state.get("review_mode", "manual"),
        "timestamp_utc": datetime.now(timezone.utc).isoformat()})
    with run.recorder.stage("gold_publish"):
        released = gold.publish(engine, run.state["latest_run_id"], run.state["threshold"])
    with engine.connect() as conn:
        counts = {t: conn.execute(text(f"SELECT count(*) FROM gold.omop_{t} WHERE release_run_id=:r"),
                                 {"r": run.state["latest_run_id"]}).scalar_one() for t in SCHEMA_SPEC}
    run.state["metrics"]["gold_counts"] = counts
    run.state["metrics"]["gold_person_count_matches_gate"] = counts["person"] == released["eligible"]
    run.state["metrics"]["machine_bronze_to_gold_s"] = sum(float(s["wall_s"]) for s in run.recorder.stages
        if s["stage"] != "source_generation" and not s["stage"].startswith(("verify_", "oracle_")))
    run.state["metrics"]["wall_bronze_to_gold_s"] = (datetime.now(timezone.utc)-datetime.fromisoformat(run.state["bronze_started_at_utc"])).total_seconds()
    # Counts and exact membership are checked independently for all four tables.
    with run.recorder.stage("verify_gold_membership"):
        with engine.connect() as conn:
            differences = {}
            for table in SCHEMA_SPEC:
                differences[table] = conn.execute(text(f"""
                    SELECT count(*) FROM (
                        (SELECT to_jsonb(t) AS row_value FROM cdm.{table} t JOIN gold.omop_person p USING(person_id)
                         WHERE p.release_run_id=:r
                         EXCEPT ALL SELECT to_jsonb(g)-'release_run_id' FROM gold.omop_{table} g WHERE g.release_run_id=:r)
                        UNION ALL
                        (SELECT to_jsonb(g)-'release_run_id' FROM gold.omop_{table} g WHERE g.release_run_id=:r
                         EXCEPT ALL SELECT to_jsonb(t) FROM cdm.{table} t JOIN gold.omop_person p USING(person_id) WHERE p.release_run_id=:r)
                    ) d
                """), {"r": run.state["latest_run_id"]}).scalar_one()
    run.state["metrics"]["gold_membership_differences"] = differences
    run.check("FR-GLD-03:membership", "PASS" if not any(differences.values()) and counts["person"] == released["eligible"] else "FAIL",
              "Full multiset comparison of each Gold table with eligible CDM rows")
    # Explicit SRS conformance probe: the current implementation is expected to
    # reject a repeated publication. Record the mismatch; never hide or fix it here.
    try:
        repeated = gold.publish(engine, run.state["latest_run_id"], run.state["threshold"])
        with engine.connect() as conn:
            after = {t: conn.execute(text(f"SELECT count(*) FROM gold.omop_{t} WHERE release_run_id=:r"),
                                     {"r": run.state["latest_run_id"]}).scalar_one() for t in SCHEMA_SPEC}
        ok = repeated is not None and after == counts
        run.check("FR-GLD-03", "PARTIAL" if ok else "FAIL", "Repeat returned a result and Gold counts checked; atomic-failure rollback not tested.")
    except Exception as exc:
        run.check("FR-GLD-03", "FAIL", f"Repeat publication raised {type(exc).__name__}; SRS requires returning existing release.")
    run.state["outcome"] = "GOLD_PUBLISHED"
    run.state["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    run.save()
    engine.dispose()


def cleanup(run, args):
    name = run.state.get("db_name", "")
    if not re.fullmatch(r"hf_pipeline_bench_[0-9a-f]{20}", name):
        raise ValueError("Refusing to remove a non-benchmark database")
    admin = get_engine("postgres")
    with admin.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.dispose()
    run.state["db_dropped"] = True
    run.save()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["ingest", "approve_mapping", "propose", "approve_corrections", "review", "publish", "report", "cleanup"])
    ap.add_argument("--case-dir", type=Path, required=True)
    ap.add_argument("--n", type=int, default=100_000)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--chunk-size", type=int, default=25_000)
    ap.add_argument("--gold-threshold", type=int, default=80)
    ap.add_argument("--reviewer", default="terminal-reviewer")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--scenario", choices=["exploratory", "gold_positive"], default="exploratory")
    ap.add_argument("--synthetic-review", action="store_true")
    args = ap.parse_args()
    if args.synthetic_review and args.scenario != "gold_positive":
        ap.error("--synthetic-review requires --scenario gold_positive")
    if not 100 <= args.n <= 10_000_000 or not 0 <= args.seed <= 1_000_000 or args.chunk_size < 1 or not 0 <= args.gold_threshold <= 100:
        ap.error("Invalid size, seed, chunk or Gold threshold")
    os.environ["CORRECTION_ALLOW_LLM_EDITS"] = "0"
    run = Run(args.case_dir)
    try:
        if args.action != "report":
            globals()[args.action](run, args)
        run.report()
        if args.action == "report":
            print((run.directory / "analysis.txt").read_text(encoding="utf-8"), flush=True)
    except Exception as exc:
        run.state["outcome"] = "FAILED"
        run.state["error"] = {"type": type(exc).__name__, "phase": args.action,
            "frames": [{"file": Path(f.filename).name, "line": f.lineno, "function": f.name}
                       for f in traceback.extract_tb(exc.__traceback__)]}
        diagnostic = getattr(getattr(exc, "orig", None), "diag", None)
        if diagnostic:
            run.state["error"]["database_message"] = diagnostic.message_primary
        run.report()
        print(json.dumps(run.state["error"]), flush=True)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
