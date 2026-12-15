"""Fixed positive-path workload, separate from the exploratory random cohort.

Two events per patient, identical bounded measurement distributions in reference
and current periods. Inject current-period range swaps in 20% of patients and
wrong days_supply in another 5%. Detector settings are never altered.
"""
from datetime import timedelta
import numpy as np
import pandas as pd
from sqlalchemy import text

from benchmark.harmonization.eval_scalability import VN_COLUMNS
from agent.harmonizer.catalog import MEASUREMENT_SLOT_META, normalize_ascii_unit
from hf_omop_demo.config_loader import read_configuration_frames


def equivalent_fixture_unit(slot, actual, expected):
    actual, expected = normalize_ascii_unit(actual), normalize_ascii_unit(expected)
    if actual == expected:
        return True
    _, mappings = read_configuration_frames()
    label = MEASUREMENT_SLOT_META[slot]["label"]
    relevant = mappings[mappings["measurement_source_value"].eq(label)]
    def transforms(unit):
        rows = relevant[relevant["source_unit"].map(normalize_ascii_unit).eq(unit)]
        return {(normalize_ascii_unit(r["canonical_unit"]), float(r["multiplier"]), float(r["conversion_offset"]))
                for r in rows.to_dict("records")}
    return bool(transforms(actual) & transforms(expected))


def dates(settings):
    return (settings.reference_end - timedelta(days=30), settings.current_start + timedelta(days=30))


def fixture_manifest(n, seed, settings):
    patients_with_current = n // 2
    def matches(mod, residue):
        first = (residue-seed) % mod
        return 0 if first >= patients_with_current else 1+(patients_with_current-1-first)//mod
    ranges, durations = matches(5, 0), matches(20, 1)
    ref, current = dates(settings)
    return {"scenario": "gold_positive_v1", "n_source_rows": n, "seed": seed,
            "reference_date": ref.isoformat(), "current_date": current.isoformat(),
            "range_error_records": ranges, "duration_error_records": durations,
            "expected_target_records": ranges+durations, "expected_operations": 2*ranges+durations,
            "clean_values": {"lvef_range_low": 10, "lvef_range_high": 80, "so_ngay_dung_thuoc": 7},
            "injection_schedule": "current events only; zero-based (patient+seed)%5=0 range swap; %20=1 days_supply=21",
            "detector_policy": "unchanged production SQL, IQR, PSI, IF and Gold threshold"}


def positive_chunk(start, count, seed, settings):
    index = np.arange(start, start + count, dtype=np.int64)
    patient, phase = index // 2, index % 2
    ref, current = dates(settings)
    if not settings.reference_start <= ref <= settings.reference_end or not settings.current_start <= current <= settings.current_end:
        raise ValueError("Positive fixture requires comparison windows of at least 31 days")
    event = pd.Series(pd.to_datetime(np.where(phase == 0, ref.isoformat(), current.isoformat())))
    # Deterministic by patient, independent of chunk size and comparison period.
    def u(salt):
        return ((patient * (104729 + 2 * salt) + seed * 7919 + salt * 15485863) % 1009) / 1008.0
    range_error = (phase == 1) & ((patient + seed) % 5 == 0)
    duration_error = (phase == 1) & ((patient + seed) % 20 == 1)
    frame = pd.DataFrame({
        "ma_ban_ghi": [f"SYN-R{i+1:08d}" for i in index],
        "ma_bn": [f"SYN-P{i+1:08d}" for i in patient],
        "gioi_tinh": np.where(patient % 2 == 0, "Nam", "Nu"), "nam_sinh": 1970,
        "ngay_nhap_vien": event.dt.strftime("%d/%m/%Y"), "ma_icd10": "I50.9",
        "ngay_ket_thuc_benh": (event + pd.Timedelta(days=5)).dt.strftime("%d/%m/%Y"),
        "condition_concept_override": "",
        "lvef_pct": (40 + 20*u(1)).round(2), "bnp_pgml": (100 + 100*u(2)).round(2),
        "nt_probnp_pgml": (600 + 600*u(3)).round(2), "creatinine_mgdl": (0.8 + 0.4*u(4)).round(3),
        "kali_mmol": (4 + 0.4*u(5)).round(3), "nhip_tim": (65 + 20*u(6)).round(2),
        "huyet_ap_tam_thu": (110 + 20*u(7)).round(2), "huyet_ap_tam_truong": (65 + 15*u(8)).round(2),
        "lvef_range_low": np.where(range_error, 80, 10), "lvef_range_high": np.where(range_error, 10, 80),
        "creatinine_unit_override": "mg/dL", "ma_thuoc": "DEMO_DRUG_1",
        "ngay_bat_dau_thuoc": event.dt.strftime("%d/%m/%Y"),
        "ngay_ket_thuc_thuoc": (event + pd.Timedelta(days=6)).dt.strftime("%d/%m/%Y"),
        "so_ngay_dung_thuoc": np.where(duration_error, 21, 7), "khoa_dieu_tri": "Synthetic test",
    })
    return frame[VN_COLUMNS]


def build_oracle(conn, seed, current):
    """Expected target IDs from source identity and injection schedule, not agent ops."""
    conn.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS eval")
    conn.exec_driver_sql("""CREATE TABLE eval.expected_ops (
        table_name text, record_id bigint, column_name text, old_value text, new_value text,
        PRIMARY KEY(table_name,record_id,column_name))""")
    conn.execute(text("""
        INSERT INTO eval.expected_ops
        SELECT 'measurement',m.measurement_id,v.col,v.old_value,v.new_value
        FROM cdm.measurement m JOIN cdm.person p USING(person_id)
        CROSS JOIN (VALUES ('range_low','80','10'),('range_high','10','80')) v(col,old_value,new_value)
        WHERE m.measurement_source_value='LVEF' AND m.measurement_date=:current
          AND (substring(p.person_source_value from '[0-9]+$')::bigint - 1 + :seed) % 5 = 0
    """), {"current": current, "seed": seed})
    conn.execute(text("""
        INSERT INTO eval.expected_ops
        SELECT 'drug_exposure',d.drug_exposure_id,'days_supply','21','7'
        FROM cdm.drug_exposure d JOIN cdm.person p USING(person_id)
        WHERE d.drug_exposure_start_date=:current
          AND (substring(p.person_source_value from '[0-9]+$')::bigint - 1 + :seed) % 20 = 1
    """), {"current": current, "seed": seed})
    conn.exec_driver_sql("CREATE TABLE eval.clean_hashes(table_name text,record_id bigint,expected_hash text, PRIMARY KEY(table_name,record_id))")
    for table, pk in (("person","person_id"),("condition_occurrence","condition_occurrence_id"),
                      ("measurement","measurement_id"),("drug_exposure","drug_exposure_id")):
        expected = "to_jsonb(t)"
        if table == "measurement":
            expected = "CASE WHEN t.measurement_source_value='LVEF' THEN to_jsonb(t) || '{\"range_low\":10,\"range_high\":80}'::jsonb ELSE to_jsonb(t) END"
        elif table == "drug_exposure":
            expected = "to_jsonb(t) || '{\"days_supply\":7}'::jsonb"
        conn.exec_driver_sql(f"INSERT INTO eval.clean_hashes SELECT '{table}',{pk},md5(({expected})::text) FROM cdm.{table} t")
    return conn.exec_driver_sql("SELECT count(*) FROM eval.expected_ops").scalar_one()


def expected_ops(conn):
    return {(r["table_name"], int(r["record_id"]), r["column_name"], r["old_value"], r["new_value"])
            for r in conn.exec_driver_sql("SELECT * FROM eval.expected_ops").mappings()}


def verify_clean(conn):
    totals = {"target_records": 0, "target_mismatches": 0, "clean_records_damaged": 0, "unexpected_records": 0}
    for table, pk in (("person","person_id"),("condition_occurrence","condition_occurrence_id"),
                      ("measurement","measurement_id"),("drug_exposure","drug_exposure_id")):
        row = conn.execute(text(f"""
            WITH checked AS (
                SELECT h.record_id,(t.{pk} IS NULL OR md5(to_jsonb(t)::text) <> h.expected_hash) AS mismatch,
                    EXISTS(SELECT 1 FROM eval.expected_ops o WHERE o.table_name=h.table_name AND o.record_id=h.record_id) AS target
                FROM eval.clean_hashes h LEFT JOIN cdm.{table} t ON t.{pk}=h.record_id WHERE h.table_name=:table
            ) SELECT count(*) FILTER (WHERE target) AS target_records,
                     count(*) FILTER (WHERE target AND mismatch) AS target_mismatches,
                     count(*) FILTER (WHERE NOT target AND mismatch) AS clean_records_damaged FROM checked
        """), {"table": table}).mappings().one()
        for key, value in row.items():
            totals[key] += int(value)
        totals["unexpected_records"] += conn.execute(text(f"""SELECT count(*) FROM cdm.{table} t WHERE NOT EXISTS (
            SELECT 1 FROM eval.clean_hashes h WHERE h.table_name=:table AND h.record_id=t.{pk})"""), {"table": table}).scalar_one()
    totals["record_correction_accuracy"] = (1-totals["target_mismatches"]/totals["target_records"]) if totals["target_records"] else None
    return totals
