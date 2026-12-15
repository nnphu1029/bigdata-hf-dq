"""Check controlled creatinine values from Bronze through canonical analysis."""

from argparse import ArgumentParser
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np

from agent.harmonizer.orchestrator import create_orchestrator_from_env
from agent.harmonizer.profiler import profile_bronze_table
from benchmark.harmonization.eval_scalability import (
    _create_isolated_database,
    _drop_isolated_database,
    _reset_schemas,
)
from generator.single_source import build_single_source_dataset
from hf_omop_demo.bronze_etl import normalize_from_mapping
from hf_omop_demo.config_loader import load_configuration
from hf_omop_demo.phase2_prepare import run_phase2
from hf_omop_demo.source_loader import load_single_source_dataframe


CASES = (
    ("vn_hospital", "creatinine_mgdl", "creatinine_unit_override", "mg/dL", 1.0),
    ("eu_si_hospital", "creat_umol", "creat_unit_override", "umol/L", 88.4),
)
ROWS = 300
EXPECTED_VALUE = 88.4
EXPECTED_UNIT = "umol/L"
ABSOLUTE_TOLERANCE = 1e-6


def evaluate(engine, output_dir):
    orchestrator = create_orchestrator_from_env(
        decision_backend_name="heuristic", llm_backend_name="none"
    )
    results = []
    for preset, value_column, unit_column, unit, source_value in CASES:
        _reset_schemas(engine)
        load_configuration(engine)
        dataset = build_single_source_dataset(n=ROWS, seed=42, rates={}, preset=preset)
        frame = dataset["df"]
        frame[value_column] = source_value
        frame[unit_column] = unit
        filename = f"{preset}.csv"
        load_single_source_dataframe(frame, filename, engine=engine)
        profile = profile_bronze_table(engine, table="bronze.raw_source", source_name=filename)
        mapping = orchestrator.propose_mapping(profile, mode="heuristic")
        normalize_from_mapping(mapping, engine=engine, reviewer="benchmark-oracle")

        measurements, _ = run_phase2(engine, output_dir / preset)
        creatinine = measurements.loc[measurements["measurement_source_value"].eq("Creatinine")]
        source_ok = (
            creatinine["unit_source_value"].eq(unit)
            & np.isclose(creatinine["value_as_number"], source_value, rtol=0, atol=ABSOLUTE_TOLERANCE)
        )
        canonical_ok = (
            creatinine["canonical_unit"].eq(EXPECTED_UNIT)
            & np.isclose(creatinine["canonical_value"], EXPECTED_VALUE, rtol=0, atol=ABSOLUTE_TOLERANCE)
        )
        results.append({
            "preset": preset,
            "source_value": source_value,
            "source_unit": unit,
            "expected_rows": len(frame),
            "observed_creatinine_rows": len(creatinine),
            "correct_source_rows": int(source_ok.sum()),
            "correct_canonical_rows": int(canonical_ok.sum()),
            "passed": len(frame) == len(creatinine) == int(source_ok.sum()) == int(canonical_ok.sum()),
        })
    return results


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    database = "hf_conversion_bench_" + uuid4().hex
    engine = _create_isolated_database(database)
    try:
        with engine.connect() as connection:
            postgres_version = connection.exec_driver_sql("SHOW server_version").scalar_one()
        with TemporaryDirectory(prefix="hf-conversion-") as directory:
            results = evaluate(engine, Path(directory))
        args.output.parent.mkdir(parents=True, exist_ok=True)
        report = {
            "measured_at_utc": datetime.now(timezone.utc).isoformat(),
            "postgres_version": postgres_version,
            "mapping_mode": "heuristic",
            "expected_canonical_value": EXPECTED_VALUE,
            "expected_canonical_unit": EXPECTED_UNIT,
            "absolute_tolerance": ABSOLUTE_TOLERANCE,
            "cases": results,
        }
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return int(not all(result["passed"] for result in results))
    finally:
        _drop_isolated_database(database, engine)


if __name__ == "__main__":
    raise SystemExit(main())
