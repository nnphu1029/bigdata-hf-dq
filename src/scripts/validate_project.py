"""Run offline checks on the project catalogue, SQL files and config templates.

This validation does not need PostgreSQL. It catches missing files and basic
scope/configuration errors before a developer starts an integration run.
"""
from __future__ import annotations

import csv
import math
import re
import sys
from pathlib import Path

SOURCE_ROOT = Path(__file__).resolve().parents[1]
ROOT = SOURCE_ROOT.parent
REQUIRED_RULE_COLUMNS = {
    "rule_id", "sql_file", "category", "severity", "scope", "description", "enabled"
}
ALLOWED_QUALIFIED_TABLES = {
    "cdm.person",
    "cdm.condition_occurrence",
    "cdm.measurement",
    "cdm.drug_exposure",
    "dq_config.measurement_definition",
    "dq_config.measurement_unit_map",
}
SEVERITIES = {"ERROR", "WARNING", "REVIEW", "INFO"}


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read a UTF-8 CSV and return its header and rows for static checks."""
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        return list(reader.fieldnames or []), list(reader)


def validate() -> list[str]:
    """Return a list of project validation errors; an empty list means pass."""
    errors: list[str] = []
    catalog_path = SOURCE_ROOT / "rules" / "rule_catalog.csv"
    header, rules = read_csv(catalog_path)
    missing_columns = REQUIRED_RULE_COLUMNS - set(header)
    if missing_columns:
        errors.append(f"rule_catalog.csv missing columns: {sorted(missing_columns)}")

    rule_ids = [row.get("rule_id", "") for row in rules]
    if len(rule_ids) != len(set(rule_ids)):
        errors.append("rule_catalog.csv contains duplicate rule_id values")

    catalog_files: set[str] = set()
    for row in rules:
        rule_id = row.get("rule_id", "")
        filename = row.get("sql_file", "")
        if Path(filename).name != filename or not filename.endswith(".sql"):
            errors.append(f"{rule_id}: unsafe SQL filename {filename!r}")
            continue
        if filename in catalog_files:
            errors.append(f"SQL file is assigned to more than one rule: {filename}")
        catalog_files.add(filename)
        if row.get("severity", "").upper() not in SEVERITIES:
            errors.append(f"{rule_id}: unsupported severity {row.get('severity')!r}")
        if row.get("enabled", "").lower() not in {"true", "false", "1", "0", "yes", "no"}:
            errors.append(f"{rule_id}: enabled must be a boolean string")

        sql_path = SOURCE_ROOT / "rules" / "sql" / filename
        if not sql_path.is_file():
            errors.append(f"{rule_id}: SQL file does not exist: {filename}")
            continue
        sql = sql_path.read_text(encoding="utf-8")
        # Strip comments before checking that every rule is a read-only query.
        code_only = "\n".join(
            line for line in sql.splitlines() if not line.lstrip().startswith("--")
        ).strip()
        if not code_only.upper().startswith(("SELECT", "WITH")):
            errors.append(f"{rule_id}: rule must be a read-only SELECT/CTE query")
        if ";" in code_only.rstrip(";\n "):
            errors.append(f"{rule_id}: multiple SQL statements are not allowed")
        if re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE|GRANT|REVOKE)\b", code_only, re.I):
            errors.append(f"{rule_id}: data-changing or DDL keyword found in rule query")
        # Query execution checks actual returned columns. These static checks
        # ensure each query follows the documented five-field result contract.
        for output_name in ("table_name", "record_id", "event_timestamp", "evidence_json"):
            if not re.search(rf"\bAS\s+{output_name}\b", sql, flags=re.IGNORECASE):
                errors.append(f"{rule_id}: SQL does not explicitly alias {output_name}")
        if not re.search(r"\b(?:\w+\.)?person_id\b", sql, flags=re.IGNORECASE):
            errors.append(f"{rule_id}: SQL does not return person_id")

        # A simple FROM/JOIN scan guards the intended input boundary. CTE names
        # and LATERAL are unqualified and therefore not treated as base tables.
        references = re.findall(
            r"^\s*(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)",
            code_only,
            flags=re.IGNORECASE | re.MULTILINE,
        )
        for reference in references:
            if reference.lower() not in ALLOWED_QUALIFIED_TABLES:
                errors.append(f"{rule_id}: out-of-scope table reference {reference}")

    # The human-readable rule guide must cover every registered rule exactly once.
    rule_guide = ROOT / "docs" / "SQL_RULES.md"
    guide_text = rule_guide.read_text(encoding="utf-8") if rule_guide.exists() else ""
    missing_guide_entries = [
        rule_id for rule_id in rule_ids
        if f"`{rule_id}`" not in guide_text
    ]
    if missing_guide_entries:
        errors.append(f"SQL_RULES.md missing rule descriptions: {missing_guide_entries}")

    actual_files = {path.name for path in (SOURCE_ROOT / "rules" / "sql").glob("*.sql")}
    unregistered = sorted(actual_files - catalog_files)
    if unregistered:
        errors.append(f"SQL files not registered in rule_catalog.csv: {unregistered}")

    expected_configs = {
        "measurement_definitions.csv": {
            "measurement_concept_id", "measurement_source_value", "feature_name",
            "requires_numeric", "requires_unit", "enable_iqr", "enable_psi",
            "enable_model", "is_active",
        },
        "unit_mapping.csv": {
            "measurement_concept_id", "unit_concept_id", "measurement_source_value",
            "source_unit", "canonical_unit", "multiplier", "conversion_offset", "mapping_note",
        },
    }
    config_rows: dict[str, list[dict[str, str]]] = {}
    for filename, expected in expected_configs.items():
        path = ROOT / "config" / filename
        header, rows = read_csv(path)
        config_rows[filename] = rows
        if expected - set(header):
            errors.append(f"{filename} missing columns: {sorted(expected - set(header))}")

    valid_boolean_values = {"true", "false", "1", "0", "yes", "no"}
    definition_rows = config_rows.get("measurement_definitions.csv", [])
    feature_names: set[str] = set()
    for row in definition_rows:
        name = row.get("feature_name", "").strip()
        if not name:
            errors.append("measurement_definitions.csv contains an empty feature_name")
        elif name in feature_names:
            errors.append(f"measurement_definitions.csv contains duplicate feature_name: {name}")
        feature_names.add(name)
        concept_id_text = row.get("measurement_concept_id", "").strip()
        if not concept_id_text and not row.get("measurement_source_value", "").strip():
            errors.append(f"measurement definition {name!r} has no concept ID or source value key")
        elif concept_id_text:
            try:
                if int(concept_id_text) <= 0:
                    errors.append(f"measurement definition {name!r}: concept ID must be positive; use source-value mapping for unmapped concepts")
            except ValueError:
                errors.append(f"measurement definition {name!r}: measurement_concept_id must be an integer")
        for field in ("requires_numeric", "requires_unit", "enable_iqr", "enable_psi", "enable_model", "is_active"):
            if row.get(field, "").strip().lower() not in valid_boolean_values:
                errors.append(f"measurement definition {name!r}: {field} must be boolean")

    def parse_finite_number(value: str, filename: str, field: str, row_number: int):
        try:
            number = float(value)
        except (TypeError, ValueError):
            errors.append(f"{filename} row {row_number}: {field} is not numeric")
            return None
        if not math.isfinite(number):
            errors.append(f"{filename} row {row_number}: {field} must be finite")
        return number

    unit_rows = config_rows.get("unit_mapping.csv", [])
    seen_concept_pairs: set[tuple[str, str]] = set()
    seen_source_pairs: set[tuple[str, str]] = set()
    for row_number, row in enumerate(unit_rows, start=2):
        concept_id = row.get("measurement_concept_id", "").strip()
        unit_id = row.get("unit_concept_id", "").strip()
        source_value = row.get("measurement_source_value", "").strip().casefold()
        source_unit = row.get("source_unit", "").strip().casefold()
        has_concept_pair = bool(concept_id and unit_id)
        has_source_pair = bool(source_value and source_unit)
        if not has_concept_pair and not has_source_pair:
            errors.append(f"unit_mapping.csv row {row_number}: requires a concept pair or source-value/unit pair")
        if bool(concept_id) != bool(unit_id):
            errors.append(f"unit_mapping.csv row {row_number}: concept mapping must include both IDs")
        if has_concept_pair:
            try:
                if int(concept_id) <= 0 or int(unit_id) <= 0:
                    errors.append(f"unit_mapping.csv row {row_number}: concept IDs must be positive; use source mapping when concepts are unmapped")
            except ValueError:
                errors.append(f"unit_mapping.csv row {row_number}: concept IDs must be integers")
        if bool(source_value) != bool(source_unit):
            errors.append(f"unit_mapping.csv row {row_number}: source mapping must include both source fields")
        if not row.get("canonical_unit", "").strip():
            errors.append(f"unit_mapping.csv row {row_number}: canonical_unit is required")
        multiplier = parse_finite_number(row.get("multiplier", ""), "unit_mapping.csv", "multiplier", row_number)
        parse_finite_number(
            row.get("conversion_offset", ""), "unit_mapping.csv", "conversion_offset", row_number
        )
        if multiplier is not None and multiplier <= 0:
            errors.append(f"unit_mapping.csv row {row_number}: multiplier must be positive")
        if has_concept_pair:
            pair = (concept_id, unit_id)
            if pair in seen_concept_pairs:
                errors.append(f"unit_mapping.csv row {row_number}: duplicate concept/unit pair {pair}")
            seen_concept_pairs.add(pair)
        if has_source_pair:
            pair = (source_value, source_unit)
            if pair in seen_source_pairs:
                errors.append(f"unit_mapping.csv row {row_number}: duplicate source/unit pair {pair}")
            seen_source_pairs.add(pair)

    # No external-table joins are allowed in the four-table module. The DDL
    # may create operational schemas, but it must not add custom CDM columns.
    sql_source = "\n".join(
        "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                     if not line.lstrip().startswith("--"))
        for path in (SOURCE_ROOT / "rules" / "sql").glob("*.sql")
    )
    forbidden_tables = re.findall(
        r"^\s*(?:FROM|JOIN)\s+(?:cdm\.)?(observation_period|visit_occurrence|death|concept|cdm_source)\b",
        sql_source,
        flags=re.I | re.M,
    )
    if forbidden_tables:
        errors.append(f"SQL rule files reference out-of-scope tables: {sorted(set(forbidden_tables))}")

    return errors


def main() -> int:
    """Print a concise report suitable for local and CI execution."""
    errors = validate()
    if errors:
        print("PROJECT VALIDATION FAILED")
        for error in errors:
            print(f" - {error}")
        return 1
    print("PROJECT VALIDATION PASSED")
    print(f" - SQL rules: {len(list((SOURCE_ROOT / 'rules' / 'sql').glob('*.sql')))}")
    print(" - Clinical input tables: PERSON, CONDITION_OCCURRENCE, MEASUREMENT, DRUG_EXPOSURE")
    print(" - No Splink or DQD runtime dependency")
    return 0


if __name__ == "__main__":
    sys.exit(main())
