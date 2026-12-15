"""Synthetic CDM workload and independent, policy-labelled correction oracle.

N is the TOTAL CDM row count, not Bronze rows. No clinical recovery is claimed:
NULL/zero are explicitly labelled acceptable remediation, not recovered truth.
The engine receives findings and current CDM values, never expected operations.
"""
from __future__ import annotations

from dataclasses import dataclass
from sqlalchemy import text

TABLES = ("person", "condition_occurrence", "measurement", "drug_exposure")
PK = dict(zip(TABLES, ("person_id", "condition_occurrence_id", "measurement_id", "drug_exposure_id")))


@dataclass(frozen=True)
class Case:
    table: str
    rule: str
    dirty: dict[str, str]  # trusted SQL literals, NOT model/user generated SQL
    expected: dict[str, tuple[str | None, str | None]]
    evidence: str = "'{}'"


CASES = (
    Case("person", "PERSON_BIRTH_COMPONENTS_INVALID", {"month_of_birth": "13"},
         {"month_of_birth": ("13", None), "day_of_birth": ("15", None)}),
    Case("person", "PERSON_BIRTH_YEAR_RANGE", {"year_of_birth": "1800"}, {}),
    Case("condition_occurrence", "CONCEPT_ID_NEGATIVE", {"condition_concept_id": "-7"},
         {"condition_concept_id": ("-7", "0")}, "'{\"field_name\":\"condition_concept_id\"}'"),
    Case("condition_occurrence", "CONDITION_DATE_ORDER",
         {"condition_start_date": "DATE '2025-01-05'", "condition_end_date": "DATE '2025-01-01'"},
         {"condition_start_date": ("2025-01-05", "2025-01-01"),
          "condition_end_date": ("2025-01-01", "2025-01-05")}),
    Case("measurement", "MEASUREMENT_RANGE_ORDER", {"range_low": "80", "range_high": "20"},
         {"range_low": ("80", "20"), "range_high": ("20", "80")}),
    Case("measurement", "MEASUREMENT_RESULT_MISSING", {"value_as_number": "NULL"},
         {"value_as_number": (None, "42")}),
    # Same rule, insufficient source evidence: must abstain for this record.
    Case("measurement", "MEASUREMENT_RESULT_MISSING",
         {"value_as_number": "NULL", "value_source_value": "'ERR'"}, {}),
    Case("drug_exposure", "DRUG_NEGATIVE_REFILLS", {"refills": "-1"}, {"refills": ("-1", None)}),
    Case("drug_exposure", "DRUG_NEGATIVE_QUANTITY", {"quantity": "-5"}, {}),
)

BASE = {
    "person": {"person_id": "i", "gender_concept_id": "0", "year_of_birth": "1970",
               "month_of_birth": "6", "day_of_birth": "15", "race_concept_id": "0", "ethnicity_concept_id": "0"},
    "condition_occurrence": {"condition_occurrence_id": "i", "person_id": "i", "condition_concept_id": "0",
        "condition_start_date": "DATE '2025-01-01'", "condition_end_date": "DATE '2025-01-05'", "condition_type_concept_id": "0"},
    "measurement": {"measurement_id": "i", "person_id": "i", "measurement_concept_id": "0",
        "measurement_date": "DATE '2025-01-01'", "measurement_type_concept_id": "0", "value_as_number": "42",
        "value_source_value": "'42'", "range_low": "20", "range_high": "80"},
    "drug_exposure": {"drug_exposure_id": "i", "person_id": "i", "drug_concept_id": "0",
        "drug_exposure_start_date": "DATE '2025-01-01'", "drug_exposure_end_date": "DATE '2025-01-05'",
        "drug_type_concept_id": "0", "refills": "0", "quantity": "5", "days_supply": "5"},
}


def table_counts(n: int) -> dict[str, int]:
    return {t: n // 4 + int(j < n % 4) for j, t in enumerate(TABLES)}


def table_cases(table: str) -> list[Case]:
    return [c for c in CASES if c.table == table]


def oracle_case(table: str, record_id: int, seed: int, period: int) -> Case | None:
    if (record_id + seed) % period:
        return None
    cases = table_cases(table)
    return cases[((record_id + seed) // period) % len(cases)]


def prepare_fixture(conn, n: int, seed: int, period: int, run_id: str) -> dict:
    counts = table_counts(n)
    conn.execute(text("INSERT INTO analytics.dq_run(run_id,status,finished_at) VALUES (:r,'COMPLETED',now())"), {"r": run_id})
    expected_ops = manual_records = findings = 0
    case_counts = []
    for table, count in counts.items():
        cases, base = table_cases(table), BASE[table]
        selected = f"(i + {seed}) % {period} = 0"
        choice = f"((i + {seed}) / {period}) % {len(cases)}"
        values = []
        for col, clean in base.items():
            branches = " ".join(f"WHEN {selected} AND {choice} = {idx} THEN {c.dirty[col]}"
                                for idx, c in enumerate(cases) if col in c.dirty)
            values.append(f"CASE {branches} ELSE {clean} END" if branches else clean)
        conn.exec_driver_sql(f"INSERT INTO cdm.{table} ({','.join(base)}) SELECT {','.join(values)} FROM generate_series(1,{count}) s(i)", execution_options={"no_parameters": True})
        for idx, case in enumerate(cases):
            where = f"{selected} AND {choice} = {idx}"
            actual = conn.exec_driver_sql(f"SELECT count(*) FROM generate_series(1,{count}) s(i) WHERE {where}", execution_options={"no_parameters": True}).scalar_one()
            expected_ops += actual * len(case.expected)
            manual_records += actual if not case.expected else 0
            findings += actual
            case_counts.append({"table": table, "rule_id": case.rule, "variant": idx,
                                "records": actual, "expected_operations": actual * len(case.expected)})
            conn.execute(text(f"""
                INSERT INTO analytics.issue_detail
                (run_id,issue_id,engine,rule_id,category,issue_type,severity,scope,table_name,record_id,person_id,evidence_json)
                SELECT :r, md5(:rule || :table || i::text),'CUSTOM_SQL',:rule,'BENCHMARK',:rule,'ERROR','RECORD',:table,
                       i::text,i,{case.evidence} FROM generate_series(1,{count}) s(i) WHERE {where}
            """), {"r": run_id, "rule": case.rule, "table": table})
    conn.execute(text("""
        INSERT INTO analytics.issue_group
        (run_id,group_id,engine,category,issue_type,rule_id,severity,table_name,issue_count,person_count)
        SELECT run_id,md5(table_name || rule_id),engine,category,issue_type,rule_id,severity,table_name,
               count(*),count(DISTINCT person_id)
        FROM analytics.issue_detail WHERE run_id=:r
        GROUP BY run_id,engine,category,issue_type,rule_id,severity,table_name
    """), {"r": run_id})
    return {"cdm_counts": counts, "finding_count": findings, "expected_operations": expected_ops,
            "manual_records": manual_records, "case_counts": case_counts,
            "actual_error_rate": findings / n}


def score_proposals(proposals, truth: dict, seed: int, period: int) -> dict:
    """Exact old/new operation scoring; unexpected/duplicate ops are false positives.

    Expected IDs are derived from the independent fixture schedule. Full coverage
    requires all expected cells, including both sides of a swap. Manual and clean
    targets are never allowed to acquire operations.
    """
    seen = set()
    manual_rows_touched, clean_rows_touched = set(), set()
    tp = fp = invalid = manual_touched = clean_touched = 0
    by_rule = {}
    mismatches = []
    for prop in proposals:
        for op in prop.ops:
            key = (op.table, op.record_id, op.column)
            case = oracle_case(op.table, op.record_id, seed, period) if op.table in TABLES else None
            in_bounds = op.table in truth["cdm_counts"] and 1 <= op.record_id <= truth["cdm_counts"][op.table]
            expected = case.expected.get(op.column) if case and in_bounds else None
            valid = True
            try:
                op.validate()
            except (ValueError, TypeError):
                valid = False
                invalid += 1
            ok = valid and op.kind == "update" and expected is not None and (op.old, op.new) == expected and key not in seen
            seen.add(key)
            tp += int(ok)
            fp += int(not ok)
            clean_touched += int(case is None or not in_bounds)
            manual_touched += int(case is not None and not case.expected and in_bounds)
            if case is None or not in_bounds:
                clean_rows_touched.add((op.table, op.record_id))
            if case is not None and not case.expected and in_bounds:
                manual_rows_touched.add((op.table, op.record_id))
            tally = by_rule.setdefault(prop.rule_id, {"tp": 0, "fp": 0})
            tally["tp" if ok else "fp"] += 1
            if not ok and len(mismatches) < 30:
                mismatches.append({"table": op.table, "id": op.record_id, "column": op.column, "expected": expected,
                                   "old": op.old, "new": op.new})
    total = tp + fp
    for case in truth.get("case_counts", []):
        tally = by_rule.setdefault(case["rule_id"], {"tp": 0, "fp": 0})
        tally["expected_operations"] = tally.get("expected_operations", 0) + case["expected_operations"]
    for tally in by_rule.values():
        expected = tally.get("expected_operations", 0)
        tally["recall"] = tally["tp"] / expected if expected else None
    clean_records = sum(truth["cdm_counts"].values()) - truth.get("finding_count", 0)
    return {"operations": total, "correct_operations": tp, "incorrect_operations": fp,
            "missed_operations": truth["expected_operations"] - tp,
            "operation_precision": tp / total if total else None,
            "operation_recall": tp / truth["expected_operations"] if truth["expected_operations"] else None,
            "invalid_operations": invalid, "manual_target_operations": manual_touched,
            "clean_target_operations": clean_touched,
            "manual_abstention_rate": 1 - len(manual_rows_touched) / truth["manual_records"] if truth.get("manual_records") else None,
            "clean_record_damage_rate": len(clean_rows_touched) / clean_records if clean_records else None,
            "by_rule": by_rule, "mismatch_samples": mismatches}
