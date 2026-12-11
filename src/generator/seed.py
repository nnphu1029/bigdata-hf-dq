"""Create a deterministic synthetic dataset and load external rule configuration.

WARNING: These rows and concept IDs are synthetic fixtures for software testing.
They are not OHDSI vocabulary mappings and are not clinical reference data.
"""
from __future__ import annotations

import os
import random
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from hf_omop_demo.config_loader import load_configuration
from hf_omop_demo.db import SOURCE_ROOT, execute_sql_file, get_engine
from hf_omop_demo.gold import set_demo_revision
from hf_omop_demo.schema_validation import validate_schema

SEED = 20261207
N_PERSONS = 300

# Deliberately synthetic integer identifiers. Production must replace these
# with concepts mapped using the official OHDSI Standardized Vocabularies.
CONCEPT = {
    "TYPE_EHR": 2_000_000_010,
    "HF": 2_000_000_101,
    "HYPERTENSION": 2_000_000_102,
    "DIABETES": 2_000_000_103,
    "CAD": 2_000_000_104,
    "AF": 2_000_000_105,
    "CKD": 2_000_000_106,
    "LVEF": 2_000_000_201,
    "BNP": 2_000_000_202,
    "NTPROBNP": 2_000_000_203,
    "CREATININE": 2_000_000_204,
    "POTASSIUM": 2_000_000_205,
    "HEART_RATE": 2_000_000_206,
    "SYSTOLIC_BP": 2_000_000_207,
    "DIASTOLIC_BP": 2_000_000_208,
    "DRUG_1": 2_000_000_301,
    "DRUG_2": 2_000_000_302,
    "DRUG_3": 2_000_000_303,
    "UNIT_PERCENT": 2_000_000_401,
    "UNIT_PG_ML": 2_000_000_402,
    "UNIT_MG_DL": 2_000_000_403,
    "UNIT_MMOL_L": 2_000_000_405,
    "UNIT_PER_MIN": 2_000_000_406,
    "UNIT_MMHG": 2_000_000_407,
}

MEASURES = [
    ("LVEF", CONCEPT["LVEF"], "%", CONCEPT["UNIT_PERCENT"], 40.0, 12.0),
    ("BNP", CONCEPT["BNP"], "pg/mL", CONCEPT["UNIT_PG_ML"], 220.0, 150.0),
    ("NT-proBNP", CONCEPT["NTPROBNP"], "pg/mL", CONCEPT["UNIT_PG_ML"], 900.0, 650.0),
    ("Creatinine", CONCEPT["CREATININE"], "mg/dL", CONCEPT["UNIT_MG_DL"], 1.15, 0.35),
    ("Potassium", CONCEPT["POTASSIUM"], "mmol/L", CONCEPT["UNIT_MMOL_L"], 4.2, 0.45),
    ("Heart rate", CONCEPT["HEART_RATE"], "/min", CONCEPT["UNIT_PER_MIN"], 78.0, 12.0),
    ("Systolic BP", CONCEPT["SYSTOLIC_BP"], "mmHg", CONCEPT["UNIT_MMHG"], 125.0, 18.0),
    ("Diastolic BP", CONCEPT["DIASTOLIC_BP"], "mmHg", CONCEPT["UNIT_MMHG"], 76.0, 12.0),
]


def _random_birth_date(rng: random.Random, base_date: date) -> date:
    """Generate a deterministic birth date within a broad synthetic cohort."""
    earliest = date(1940, 1, 1)
    latest = date(2005, 12, 31)
    days = (latest - earliest).days
    return earliest + timedelta(days=rng.randint(0, days))


def _generate_person_rows(rng: random.Random) -> tuple[pd.DataFrame, dict[int, date]]:
    rows: list[dict] = []
    birth_dates: dict[int, date] = {}
    for person_id in range(1, N_PERSONS + 1):
        birth = _random_birth_date(rng, date.today())
        gender_code = rng.choice(["M", "F"])
        # 8507 and 8532 are commonly used OMOP gender concepts. The remaining
        # demographic fields use concept_id=0 to indicate no supplied mapping.
        gender_concept_id = 8507 if gender_code == "M" else 8532
        birth_dates[person_id] = birth
        rows.append({
            "person_id": person_id,
            "gender_concept_id": gender_concept_id,
            "year_of_birth": birth.year,
            "month_of_birth": birth.month,
            "day_of_birth": birth.day,
            "birth_datetime": datetime.combine(birth, datetime.min.time()),
            "race_concept_id": 0,
            "ethnicity_concept_id": 0,
            "location_id": None,
            "provider_id": None,
            "care_site_id": None,
            "person_source_value": f"DEMO-P-{person_id:06d}",
            "gender_source_value": gender_code,
            "gender_source_concept_id": gender_concept_id,
            "race_source_value": None,
            "race_source_concept_id": 0,
            "ethnicity_source_value": None,
            "ethnicity_source_concept_id": 0,
        })

    # Plant controlled data-quality cases for dashboard demonstration.
    rows[4]["month_of_birth"] = 13
    rows[5]["day_of_birth"] = 31
    rows[5]["month_of_birth"] = 4
    rows[6]["year_of_birth"] = 2050
    rows[6]["month_of_birth"] = None
    rows[6]["day_of_birth"] = None
    rows[6]["birth_datetime"] = None

    return pd.DataFrame(rows), birth_dates


def _generate_condition_rows(
    rng: random.Random,
    birth_dates: dict[int, date],
) -> pd.DataFrame:
    condition_types = [
        CONCEPT["HF"], CONCEPT["HYPERTENSION"], CONCEPT["DIABETES"],
        CONCEPT["CAD"], CONCEPT["AF"], CONCEPT["CKD"],
    ]
    source_codes = ["SYN-HF", "SYN-HTN", "SYN-DM", "SYN-CAD", "SYN-AF", "SYN-CKD"]
    rows: list[dict] = []
    record_id = 1
    for person_id in range(1, N_PERSONS + 1):
        selected = [CONCEPT["HF"]]
        selected.extend(concept for concept in condition_types[1:] if rng.random() < 0.30)
        for concept_id in selected:
            event_date = date(rng.choice([2024, 2025, 2026]), rng.randint(1, 12), rng.randint(1, 25))
            end_date = event_date + timedelta(days=rng.randint(10, 365)) if rng.random() < 0.12 else None
            rows.append({
                "condition_occurrence_id": record_id,
                "person_id": person_id,
                "condition_concept_id": concept_id,
                "condition_start_date": event_date,
                "condition_start_datetime": datetime.combine(event_date, datetime.min.time()).replace(hour=10),
                "condition_end_date": end_date,
                "condition_end_datetime": datetime.combine(end_date, datetime.min.time()) if end_date else None,
                "condition_type_concept_id": CONCEPT["TYPE_EHR"],
                "condition_status_concept_id": None,
                "stop_reason": None,
                "provider_id": None,
                "visit_occurrence_id": None,
                "visit_detail_id": None,
                "condition_source_value": source_codes[condition_types.index(concept_id)],
                "condition_source_concept_id": None,
                "condition_status_source_value": None,
            })
            record_id += 1

    # Exact duplicate: the SQL should report a candidate but never delete it.
    duplicate = dict(rows[0])
    duplicate["condition_occurrence_id"] = record_id
    rows.append(duplicate)
    record_id += 1

    # One orphan reference, one reversed interval, one future date, and one
    # date/datetime mismatch make important rule types visible in the demo.
    orphan = dict(rows[1])
    orphan.update({"condition_occurrence_id": record_id, "person_id": 999999})
    rows.append(orphan)
    record_id += 1

    reversed_interval = dict(rows[2])
    reversed_interval.update({
        "condition_occurrence_id": record_id,
        "condition_end_date": reversed_interval["condition_start_date"] - timedelta(days=4),
        "condition_end_datetime": None,
    })
    rows.append(reversed_interval)
    record_id += 1

    future = dict(rows[3])
    future_date = date.today() + timedelta(days=45)
    future.update({
        "condition_occurrence_id": record_id,
        "condition_start_date": future_date,
        "condition_start_datetime": datetime.combine(future_date, datetime.min.time()),
        "condition_end_date": None,
        "condition_end_datetime": None,
    })
    rows.append(future)
    record_id += 1

    mismatch = dict(rows[4])
    mismatch.update({
        "condition_occurrence_id": record_id,
        "condition_start_datetime": datetime.combine(
            mismatch["condition_start_date"] + timedelta(days=1), datetime.min.time()
        ),
    })
    rows.append(mismatch)

    # An event before the recorded year of birth should be easy to identify.
    prebirth = dict(rows[5])
    prebirth.update({
        "condition_occurrence_id": record_id + 1,
        "person_id": 8,
        "condition_start_date": birth_dates[8] - timedelta(days=30),
        "condition_start_datetime": None,
        "condition_end_date": None,
        "condition_end_datetime": None,
    })
    rows.append(prebirth)
    return pd.DataFrame(rows)


def _generate_measurement_rows(
    rng: random.Random,
    np_rng: np.random.Generator,
) -> pd.DataFrame:
    anchor_dates = {
        2024: date(2024, 6, 15),
        2025: date(2025, 6, 15),
        2026: date(2026, 6, 15),
    }
    rows: list[dict] = []
    record_id = 1

    for person_id in range(1, N_PERSONS + 1):
        for year, anchor in anchor_dates.items():
            for name, concept_id, unit, unit_concept_id, mean, std in MEASURES:
                value = float(np_rng.normal(mean, std))
                # These are synthetic ranges for generating test variation only;
                # they are not clinical reference limits for real patients.
                if name == "LVEF":
                    value = float(np.clip(value, 15.0, 75.0))
                elif name == "Creatinine":
                    value = float(np.clip(value, 0.4, 2.5))
                elif name == "Potassium":
                    value = float(np.clip(value, 3.2, 5.8))

                if year == 2026 and person_id in {8, 23, 41, 77, 118, 166, 211, 254}:
                    if name == "LVEF":
                        value = rng.choice([4.0, 96.0, 145.0])
                    elif name == "Creatinine":
                        value = rng.choice([0.08, 8.5, 22.0])
                    elif name == "Potassium":
                        value = rng.choice([1.2, 8.8, 12.0])
                    elif name == "BNP":
                        value = rng.choice([2.0, 4500.0, 9000.0])

                event_date = anchor + timedelta(days=rng.randint(-45, 45))
                numeric_value = None if rng.random() < 0.025 else round(float(value), 3)
                actual_unit = unit
                actual_unit_concept = unit_concept_id
                if person_id == 17 and year == 2026 and name == "Creatinine":
                    actual_unit = "%"  # controlled unmapped-unit case
                    actual_unit_concept = CONCEPT["UNIT_PERCENT"]

                row = {
                    "measurement_id": record_id,
                    "person_id": person_id,
                    "measurement_concept_id": concept_id,
                    "measurement_date": event_date,
                    "measurement_datetime": datetime.combine(event_date, datetime.min.time()).replace(hour=9, minute=30),
                    "measurement_time": "09:30:00",
                    "measurement_type_concept_id": CONCEPT["TYPE_EHR"],
                    "operator_concept_id": None,
                    "value_as_number": numeric_value,
                    "value_as_concept_id": None,
                    "unit_concept_id": actual_unit_concept,
                    "range_low": 15.0 if name == "LVEF" else (0.4 if name == "Creatinine" else (3.2 if name == "Potassium" else None)),
                    "range_high": 75.0 if name == "LVEF" else (2.5 if name == "Creatinine" else (5.8 if name == "Potassium" else None)),
                    "provider_id": None,
                    "visit_occurrence_id": None,
                    "visit_detail_id": None,
                    "measurement_source_value": name,
                    "measurement_source_concept_id": None,
                    "unit_source_value": actual_unit,
                    "unit_source_concept_id": actual_unit_concept,
                    "value_source_value": None if numeric_value is None else str(numeric_value),
                    "measurement_event_id": None,
                    "meas_event_field_concept_id": None,
                }

                # Plant examples for value/interval/date checks.
                if person_id == 19 and year == 2026 and name == "LVEF":
                    row["value_as_concept_id"] = 0  # both value representations present
                if person_id == 20 and year == 2026 and name == "BNP":
                    row["value_as_number"] = float("nan")
                if person_id == 21 and year == 2026 and name == "LVEF":
                    row["range_low"], row["range_high"] = 80.0, 20.0
                if person_id == 18 and year == 2026 and name == "Systolic BP":
                    row["measurement_datetime"] = datetime.combine(event_date + timedelta(days=1), datetime.min.time())
                if person_id == 22 and year == 2026 and name == "BNP":
                    future_date = date.today() + timedelta(days=60)
                    row["measurement_date"] = future_date
                    row["measurement_datetime"] = datetime.combine(future_date, datetime.min.time())

                rows.append(row)
                record_id += 1

    # Exact duplicate with a new primary key.
    duplicate = dict(rows[0])
    duplicate["measurement_id"] = record_id
    rows.append(duplicate)
    record_id += 1

    # Orphan PERSON reference.
    orphan = dict(rows[-2])
    orphan.update({"measurement_id": record_id, "person_id": 999999})
    rows.append(orphan)
    for index, overrides in enumerate((
        {"value_as_number": float("inf")},
        {"measurement_concept_id": 0, "measurement_source_value": "DEMO-UNMAPPED-MEASUREMENT",
         "value_as_number": 40.0, "value_source_value": "40.0"},
        {"measurement_concept_id": -1},
    ), start=1):
        rows.append({**rows[0], **overrides, "measurement_id": record_id + index})

    return pd.DataFrame(rows)


def _generate_drug_rows(rng: random.Random) -> pd.DataFrame:
    drug_concepts = [CONCEPT["DRUG_1"], CONCEPT["DRUG_2"], CONCEPT["DRUG_3"]]
    rows: list[dict] = []
    record_id = 1
    for person_id in range(1, N_PERSONS + 1):
        for _ in range(rng.randint(2, 5)):
            start = date(rng.choice([2024, 2025, 2026]), rng.randint(1, 12), rng.randint(1, 25))
            duration = rng.randint(14, 120)
            end = start + timedelta(days=duration)
            days_supply = duration + 1
            quantity = round(rng.uniform(10, 90), 2)
            refills = rng.randint(0, 3)

            if person_id == 29 and record_id % 2 == 0:
                end = start - timedelta(days=3)  # intentionally reversed interval
            if person_id == 31 and record_id % 3 == 0:
                quantity = -2.0
            if person_id == 32 and record_id % 3 == 0:
                refills = -1
            if person_id == 33 and record_id % 3 == 0:
                days_supply = -7
            if person_id == 34 and record_id % 3 == 0:
                days_supply = 14  # interval/days-supply inconsistency

            selected_drug_concept = rng.choice(drug_concepts)
            rows.append({
                "drug_exposure_id": record_id,
                "person_id": person_id,
                "drug_concept_id": selected_drug_concept,
                "drug_exposure_start_date": start,
                "drug_exposure_start_datetime": datetime.combine(start, datetime.min.time()),
                "drug_exposure_end_date": end,
                "drug_exposure_end_datetime": datetime.combine(end, datetime.min.time()),
                "verbatim_end_date": end,
                "drug_type_concept_id": CONCEPT["TYPE_EHR"],
                "stop_reason": None,
                "refills": refills,
                "quantity": quantity,
                "days_supply": days_supply,
                "sig": None,
                "route_concept_id": None,
                "lot_number": None,
                "provider_id": None,
                "visit_occurrence_id": None,
                "visit_detail_id": None,
                "drug_source_value": f"SYN-DRUG-{drug_concepts.index(selected_drug_concept) + 1}",
                "drug_source_concept_id": None,
                "route_source_value": None,
                "dose_unit_source_value": None,
            })
            record_id += 1

    duplicate = dict(rows[0])
    duplicate["drug_exposure_id"] = record_id
    rows.append(duplicate)
    record_id += 1

    orphan = dict(rows[-2])
    orphan.update({"drug_exposure_id": record_id, "person_id": 999999})
    rows.append(orphan)
    record_id += 1

    future = dict(rows[3])
    future_date = date.today() + timedelta(days=90)
    future.update({
        "drug_exposure_id": record_id,
        "drug_exposure_start_date": future_date,
        "drug_exposure_start_datetime": datetime.combine(future_date, datetime.min.time()),
        "drug_exposure_end_date": future_date + timedelta(days=30),
        "drug_exposure_end_datetime": datetime.combine(future_date + timedelta(days=30), datetime.min.time()),
    })
    rows.append(future)
    rows.append({
        **rows[0],
        "drug_exposure_id": record_id + 1,
        "drug_exposure_start_datetime": rows[0]["drug_exposure_start_datetime"] + timedelta(days=1),
    })
    rows.append({**rows[0], "drug_exposure_id": record_id + 2, "quantity": float("inf")})
    return pd.DataFrame(rows)


def _load_external_configuration(engine) -> None:
    """Replace demo mappings after the explicit synthetic reset is approved."""
    load_configuration(engine, replace_existing=True)


def seed_demo() -> None:
    """Recreate the synthetic demo dataset after an explicit reset opt-in."""
    if os.getenv("ALLOW_DEMO_RESET", "false").strip().lower() not in {"true", "1", "yes"}:
        raise RuntimeError(
            "Refusing to reset clinical tables. Set ALLOW_DEMO_RESET=true only "
            "for a dedicated synthetic demo database. Never run seed_demo on a real registry."
        )

    engine = get_engine()
    execute_sql_file(engine, SOURCE_ROOT / "sql" / "00_schema.sql")

    # CREATE TABLE IF NOT EXISTS does not migrate an older schema. Validate
    # before truncating anything, so an incompatible legacy database fails
    # safely and the operator can point the demo at a fresh isolated database.
    validate_schema(engine)

    # Reset only the four clinical tables, run outputs, and local DQ config.
    # No schema outside this demo is truncated or dropped.
    with engine.begin() as connection:
        connection.execute(text("""
            TRUNCATE TABLE
                cdm.drug_exposure,
                cdm.measurement,
                cdm.condition_occurrence,
                cdm.person
            RESTART IDENTITY
        """))
        connection.execute(text("DELETE FROM analytics.dq_run"))
        if connection.exec_driver_sql("SELECT to_regclass('analytics.bronze_demo_load')").scalar_one() is not None:
            connection.exec_driver_sql("DELETE FROM analytics.bronze_demo_load")

    rng = random.Random(SEED)
    np_rng = np.random.default_rng(SEED)
    persons, birth_dates = _generate_person_rows(rng)
    frames = {
        "person": persons,
        "condition_occurrence": _generate_condition_rows(rng, birth_dates),
        "measurement": _generate_measurement_rows(rng, np_rng),
        "drug_exposure": _generate_drug_rows(rng),
    }

    for table_name, frame in frames.items():
        frame.to_sql(
            table_name, engine, schema="cdm", if_exists="append",
            index=False, chunksize=500, method="multi",
        )

    _load_external_configuration(engine)
    with engine.begin() as connection:
        set_demo_revision(connection)

    print("Synthetic demo data loaded. These rows are not real patient data.")
    for table_name in frames:
        count = pd.read_sql_query(
            text(f'SELECT COUNT(*) AS n FROM cdm."{table_name}"'), engine
        ).iloc[0, 0]
        print(f"cdm.{table_name}: {count:,} rows")
    print("DQ configuration loaded into dq_config.* (outside OMOP CDM).")


if __name__ == "__main__":
    seed_demo()
