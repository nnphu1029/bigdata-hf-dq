"""Measure three labeled DQ rules and the correction/Gold lifecycle on PostgreSQL."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import bindparam, text

from agent.cdm_stub import run_demo_check
from agent.correction import apply_proposal, rollback_proposal
from benchmark.harmonization.eval_scalability import (
    _create_isolated_database,
    _drop_isolated_database,
    _reset_schemas,
)
from hf_omop_demo import gold, pipeline
from hf_omop_demo.config_loader import load_configuration


RULES = ("MEASUREMENT_RANGE_ORDER", "DRUG_DATE_ORDER", "MEASUREMENT_RESULT_MISSING")
N_PEOPLE = 1000
FIND_ISSUES = text("""
    SELECT rule_id, record_id FROM analytics.issue_detail
    WHERE run_id = :run_id AND rule_id IN :rules
""").bindparams(bindparam("rules", expanding=True))
FIND_PROPOSALS = text("""
    SELECT p.group_id
    FROM analytics.cdm_proposal p JOIN analytics.issue_group g USING (run_id, group_id)
    WHERE p.run_id = :run_id AND g.rule_id IN :rules AND p.ops_json IS NOT NULL
    ORDER BY g.rule_id, p.group_id
""").bindparams(bindparam("rules", expanding=True))


def seed_case(engine, seed):
    ids = Random(seed).sample(range(1, N_PEOPLE + 1), 150)
    inverted_ranges, inverted_dates = set(ids[:50]), set(ids[50:100])
    recoverable, missing_at_source = set(ids[100:125]), set(ids[125:])
    labels = dict(zip(RULES, (inverted_ranges, inverted_dates, recoverable | missing_at_source)))
    records = [
        {"id": i, "invert_range": i in inverted_ranges, "invert_dates": i in inverted_dates,
         "missing": i in labels[RULES[2]], "missing_at_source": i in missing_at_source}
        for i in range(1, N_PEOPLE + 1)
    ]
    with engine.begin() as conn:
        conn.execute(text("""
            INSERT INTO cdm.person (person_id, gender_concept_id, year_of_birth,
                                    race_concept_id, ethnicity_concept_id)
            SELECT i, 0, 1960, 0, 0 FROM generate_series(1, :people) AS i
        """), {"people": N_PEOPLE})
        conn.execute(text("""
            INSERT INTO cdm.measurement (
                measurement_id, person_id, measurement_concept_id, measurement_date,
                measurement_type_concept_id, value_as_number, range_low, range_high,
                measurement_source_value, unit_source_value, value_source_value)
            VALUES (:id, :id, 0, DATE '2026-02-01', 0, CASE WHEN :missing THEN NULL ELSE 40 END,
                CASE WHEN :invert_range THEN 80 ELSE 20 END,
                CASE WHEN :invert_range THEN 20 ELSE 80 END,
                'LVEF', '%', CASE WHEN :missing_at_source THEN NULL ELSE '40' END)
        """), records)
        conn.execute(text("""
            INSERT INTO cdm.drug_exposure (
                drug_exposure_id, person_id, drug_concept_id, drug_exposure_start_date,
                drug_exposure_end_date, drug_type_concept_id, days_supply)
            VALUES (:id, :id, 0,
                CASE WHEN :invert_dates THEN DATE '2026-02-07' ELSE DATE '2026-02-01' END,
                CASE WHEN :invert_dates THEN DATE '2026-02-01' ELSE DATE '2026-02-07' END,
                0, 7)
        """), records)
        gold.set_demo_revision(conn)
    return labels, recoverable, missing_at_source


def read_state(engine):
    with engine.connect() as conn:
        measurement = conn.exec_driver_sql("""
            SELECT measurement_id, range_low, range_high, value_as_number
            FROM cdm.measurement ORDER BY measurement_id
        """).all()
        drug = conn.exec_driver_sql("""
            SELECT drug_exposure_id, drug_exposure_start_date, drug_exposure_end_date
            FROM cdm.drug_exposure ORDER BY drug_exposure_id
        """).all()
    return measurement, drug


def findings(engine, run_id):
    result = defaultdict(set)
    with engine.connect() as conn:
        for rule, record in conn.execute(FIND_ISSUES, {"run_id": run_id, "rules": RULES}):
            result[rule].add(int(record))
    return result


def assess(engine):
    with engine.connect() as conn:
        return gold.assess(conn, threshold=90)


def timed(function, *args, **kwargs):
    start = perf_counter()
    result = function(*args, **kwargs)
    return result, round(perf_counter() - start, 6)


def check(engine):
    result, _ = run_demo_check(engine, pipeline.run_pipeline, report=lambda _: None)
    return result


def run_case(engine, seed):
    _reset_schemas(engine)
    load_configuration(engine)
    labels, recoverable, missing_at_source = seed_case(engine, seed)
    dirty_measurement, dirty_drug = read_state(engine)
    run, dq_s = timed(check, engine)
    run_id = run["run_id"]
    flagged = findings(engine, run_id)
    counts = {
        rule: {"tp": len(labels[rule] & flagged[rule]), "fp": len(flagged[rule] - labels[rule]),
               "fn": len(labels[rule] - flagged[rule])}
        for rule in RULES
    }
    before_gold = assess(engine)
    with engine.connect() as conn:
        groups = conn.execute(FIND_PROPOSALS, {"run_id": run_id, "rules": RULES}).scalars().all()

    def apply_groups():
        for group in groups:
            result = apply_proposal(engine, run_id, group, "benchmark")
            if not result.ok:
                raise RuntimeError(result.message)

    _, apply_s = timed(apply_groups)
    fixed_measurement, fixed_drug = read_state(engine)
    clean_start, clean_end = date(2026, 2, 1), date(2026, 2, 7)
    correct = {
        RULES[0]: sum((low, high) == (20, 80) for i, low, high, _ in fixed_measurement if i in labels[RULES[0]]),
        RULES[1]: sum((start, end) == (clean_start, clean_end) for i, start, end in fixed_drug if i in labels[RULES[1]]),
        RULES[2]: sum(value == 40 for i, _, _, value in fixed_measurement if i in recoverable),
    }
    unexpected_changes = sum(
        int(old[1:3] != new[1:3] and old[0] not in labels[RULES[0]])
        + int(old[3] != new[3] and old[0] not in recoverable)
        for old, new in zip(dirty_measurement, fixed_measurement, strict=True)
    ) + sum(
        old[1:] != new[1:] and old[0] not in labels[RULES[1]]
        for old, new in zip(dirty_drug, fixed_drug, strict=True)
    )
    stale_after_edit = assess(engine) is None
    after_run, recheck_s = timed(check, engine)
    after_id = after_run["run_id"]
    remaining = findings(engine, after_id)
    after_gold = assess(engine)
    _, gold_s = timed(gold.publish, engine, after_id, 90)
    with engine.connect() as conn:
        published_ids = set(conn.execute(text(
            "SELECT person_id FROM gold.omop_person WHERE release_run_id = :run_id"
        ), {"run_id": after_id}).scalars())

    def rollback_groups():
        for group in reversed(groups):
            result = rollback_proposal(engine, run_id, group, "benchmark")
            if not result.ok:
                raise RuntimeError(result.message)

    _, rollback_s = timed(rollback_groups)
    return {
        "seed": seed, "enabled_sql_rules": len(run["enabled_rules"]),
        "detection": counts, "correct": correct,
        "repairable": {RULES[0]: len(labels[RULES[0]]), RULES[1]: len(labels[RULES[1]]),
                       RULES[2]: len(recoverable)},
        "remaining": {rule: len(remaining[rule]) for rule in RULES},
        "manual_missing_left": sum(value is None for i, _, _, value in fixed_measurement if i in missing_at_source),
        "unexpected_changes": unexpected_changes,
        "gold_before": before_gold, "gold_after": after_gold,
        "published_expected_people": published_ids == (set(range(1, N_PEOPLE + 1)) - missing_at_source),
        "stale_after_edit": stale_after_edit, "stale_after_rollback": assess(engine) is None,
        "rollback_restored": read_state(engine) == (dirty_measurement, dirty_drug),
        "seconds": {"dq_and_proposals": dq_s, "apply": apply_s, "dq_recheck": recheck_s,
                    "gold_publish": gold_s, "rollback": rollback_s},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    os.environ.update({
        "LLM_BACKEND": "none", "CORRECTION_ALLOW_LLM_EDITS": "0",
        "DQ_REFERENCE_START": "2024-01-01", "DQ_REFERENCE_END": "2025-12-31",
        "DQ_CURRENT_START": "2026-01-01", "DQ_CURRENT_END": "2026-12-31",
    })
    database = "hf_dq_bench_" + uuid4().hex
    engine = _create_isolated_database(database)
    try:
        with engine.connect() as conn:
            version = conn.exec_driver_sql("SHOW server_version").scalar_one()
        with TemporaryDirectory(prefix="hf-dq-benchmark-") as tmp, patch.object(pipeline, "ROOT", Path(tmp)):
            trials = [run_case(engine, seed) for seed in (42, 43, 44)]
        output = {"measured_at_utc": datetime.now(timezone.utc).isoformat(),
                  "postgres_version": version, "people_per_trial": N_PEOPLE,
                  "scored_rules": RULES, "trials": trials}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(output, indent=2) + "\n", encoding="utf-8")
        print(args.output)
    finally:
        _drop_isolated_database(database, engine)


if __name__ == "__main__":
    main()
