"""Single-source flat-table dataset generator for the Harmonization Agent.

Reuses clean HF cohort generation and CDM error injection from
`generator.generate`, then renders the entire batch as ONE flat table
using one of five configurable hospital schema presets.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from generator.generate import CREAT_FACTOR, inject_errors, make_clean

# Preset metadata: human-readable label, file format hint, and column mapping.
SCHEMA_PRESETS: dict[str, dict] = {
    "vn_hospital": {
        "label": "BV Tiếng Việt chuẩn (CSV, dd/mm/yyyy, mg/dL)",
        "date_format": "DD/MM/YYYY",
        "gender_map": "NAM_NU",
        "creatinine_unit": "mg/dL",
        "ntprobnp_unit": "pg/mL",
        "potassium_unit": "mmol/L",
        "heart_rate_unit": "/min",
        "dotless_icd": False,
        "include_ward_col": "khoa_dieu_tri",
        "columns": {
            "source_record_id": "ma_ban_ghi",
            "person_source_value": "ma_bn",
            "gender": "gioi_tinh",
            "year_of_birth": "nam_sinh",
            "event_date": "ngay_nhap_vien",
            "condition_code": "ma_icd10",
            "condition_end_date": "ngay_ket_thuc_benh",
            "condition_concept_id": "condition_concept_override",
            "meas_lvef": "lvef_pct",
            "meas_bnp": "bnp_pgml",
            "meas_nt_probnp": "nt_probnp_pgml",
            "meas_creatinine": "creatinine_mgdl",
            "meas_potassium": "kali_mmol",
            "meas_heart_rate": "nhip_tim",
            "meas_systolic_bp": "huyet_ap_tam_thu",
            "meas_diastolic_bp": "huyet_ap_tam_truong",
            "meas_lvef_range_low": "lvef_range_low",
            "meas_lvef_range_high": "lvef_range_high",
            "meas_creatinine_unit_col": "creatinine_unit_override",
            "drug_code": "ma_thuoc",
            "drug_start_date": "ngay_bat_dau_thuoc",
            "drug_end_date": "ngay_ket_thuc_thuoc",
            "drug_days_supply": "so_ngay_dung_thuoc",
        },
    },
    "eu_si_hospital": {
        "label": "BV Quốc tế SI (CSV, YYYY-MM-DD, umol/L, ng/L)",
        "date_format": "YYYY-MM-DD",
        "gender_map": "M_F",
        "creatinine_unit": "umol/L",
        "ntprobnp_unit": "ng/L",
        "potassium_unit": "mmol/L",
        "heart_rate_unit": "/min",
        "dotless_icd": False,
        "include_ward_col": None,
        "columns": {
            "source_record_id": "record_id",
            "person_source_value": "patient_id",
            "gender": "sex",
            "year_of_birth": "birth_year",
            "event_date": "admit_dt",
            "condition_code": "dx_code",
            "condition_end_date": "condition_end_dt",
            "condition_concept_id": "condition_concept_override",
            "meas_lvef": "ef_pct",
            "meas_bnp": "bnp_ngl",
            "meas_nt_probnp": "ntprobnp_ngl",
            "meas_creatinine": "creat_umol",
            "meas_potassium": "k_mmol",
            "meas_heart_rate": "heart_rate_min",
            "meas_systolic_bp": "systolic_bp_mmhg",
            "meas_diastolic_bp": "diastolic_bp_mmhg",
            "meas_lvef_range_low": "lvef_ref_low",
            "meas_lvef_range_high": "lvef_ref_high",
            "meas_creatinine_unit_col": "creat_unit_override",
            "drug_code": "drug_code",
            "drug_start_date": "drug_start_dt",
            "drug_end_date": "drug_end_dt",
            "drug_days_supply": "drug_days_supply",
        },
    },
    "compact_jsonl": {
        "label": "BV Rút gọn (JSONL/CSV, giới 1/2, ICD bỏ dấu chấm, mEq/L, bpm)",
        "date_format": "YYYY-MM-DD",
        "gender_map": "NUM_1_2",
        "creatinine_unit": "mg/dL",
        "ntprobnp_unit": "ng/L",
        "potassium_unit": "mEq/L",
        "heart_rate_unit": "bpm",
        "dotless_icd": True,
        "include_ward_col": None,
        "columns": {
            "source_record_id": "id",
            "person_source_value": "pid",
            "gender": "gender",
            "year_of_birth": "yob",
            "event_date": "admission",
            "condition_code": "icd",
            "condition_end_date": "dx_end",
            "condition_concept_id": "dx_cid",
            "meas_lvef": "lvef",
            "meas_bnp": "bnp",
            "meas_nt_probnp": "ntprobnp",
            "meas_creatinine": "creat",
            "meas_potassium": "potassium",
            "meas_heart_rate": "hr",
            "meas_systolic_bp": "sbp",
            "meas_diastolic_bp": "dbp",
            "meas_lvef_range_low": "ef_lo",
            "meas_lvef_range_high": "ef_hi",
            "meas_creatinine_unit_col": "creat_unit",
            "drug_code": "rx_code",
            "drug_start_date": "rx_start",
            "drug_end_date": "rx_end",
            "drug_days_supply": "rx_days",
        },
    },
    "unseen_vn_abbrev": {
        "label": "BV Viết tắt lạ - Unseen (dd/mm/yyyy, umol/L, mEq/L, bpm)",
        "date_format": "DD/MM/YYYY",
        "gender_map": "NAM_NU",
        "creatinine_unit": "umol/L",
        "ntprobnp_unit": "pg/mL",
        "potassium_unit": "mEq/L",
        "heart_rate_unit": "bpm",
        "dotless_icd": False,
        "include_ward_col": "phong_ban",
        "columns": {
            "source_record_id": "hs_id",
            "person_source_value": "bn_ma",
            "gender": "gt",
            "year_of_birth": "ns",
            "event_date": "ngay_vv",
            "condition_code": "cd_chinh",
            "condition_end_date": "ngay_kt_cd",
            "condition_concept_id": "ma_cd_id",
            "meas_lvef": "pstm",
            "meas_bnp": "chi_so_bnp",
            "meas_nt_probnp": "nt_bnp",
            "meas_creatinine": "cre_ht",
            "meas_potassium": "k_mau",
            "meas_heart_rate": "nt_tim",
            "meas_systolic_bp": "ha_tt",
            "meas_diastolic_bp": "ha_ttr",
            "meas_lvef_range_low": "pstm_thap",
            "meas_lvef_range_high": "pstm_cao",
            "meas_creatinine_unit_col": "dv_cre_goc",
            "drug_code": "ma_thuoc",
            "drug_start_date": "ngay_bd_thuoc",
            "drug_end_date": "ngay_kt_thuoc",
            "drug_days_supply": "so_ngay_dung",
        },
    },
    "header_blind": {
        "label": "BV Ẩn tên cột - Header Blind (c01..c23)",
        "date_format": "YYYY-MM-DD",
        "gender_map": "M_F",
        "creatinine_unit": "umol/L",
        "ntprobnp_unit": "pg/mL",
        "potassium_unit": "mmol/L",
        "heart_rate_unit": "/min",
        "dotless_icd": False,
        "include_ward_col": None,
        "columns": {
            "source_record_id": "c01",
            "person_source_value": "c02",
            "gender": "c03",
            "year_of_birth": "c04",
            "event_date": "c05",
            "condition_code": "c06",
            "condition_end_date": "c07",
            "condition_concept_id": "c08",
            "meas_lvef": "c09",
            "meas_bnp": "c10",
            "meas_nt_probnp": "c11",
            "meas_creatinine": "c12",
            "meas_potassium": "c13",
            "meas_heart_rate": "c14",
            "meas_systolic_bp": "c15",
            "meas_diastolic_bp": "c16",
            "meas_lvef_range_low": "c17",
            "meas_lvef_range_high": "c18",
            "meas_creatinine_unit_col": "c19",
            "drug_code": "c20",
            "drug_start_date": "c21",
            "drug_end_date": "c22",
            "drug_days_supply": "c23",
        },
    },
}


def _format_dates(series: pd.Series, date_format: str) -> pd.Series:
    dt = pd.to_datetime(series, errors="coerce")
    py_fmt = "%d/%m/%Y" if date_format == "DD/MM/YYYY" else "%Y-%m-%d"
    return dt.dt.strftime(py_fmt)


def _format_gender(series: pd.Series, gender_map: str) -> pd.Series:
    if gender_map == "NAM_NU":
        return series.map({"M": "Nam", "F": "Nu"}).fillna("")
    if gender_map == "NUM_1_2":
        return series.map({"M": "1", "F": "2"}).fillna("")
    return series.fillna("")


def build_single_source_dataset(
    n: int = 1000,
    seed: int = 42,
    rates: dict[str, float] | None = None,
    preset: str = "vn_hospital",
    on_progress=None,
    *, retain_intermediates=True,
) -> dict:
    """Generate one flat hospital DataFrame and ground truth mapping for harmonization.

    Returns dict with keys: df, truth, clean, dup, preset, ground_truth_mapping.
    """
    if preset not in SCHEMA_PRESETS:
        raise ValueError(f"Unknown schema preset: {preset!r}")

    cfg = SCHEMA_PRESETS[preset]
    rng = np.random.default_rng(seed)
    clean = make_clean(n, rng, cdm=True)
    if on_progress:
        on_progress(f"Đã sinh {len(clean):,} bản ghi gốc cho nguồn {preset}.")

    dirty, truth, dup = inject_errors(clean, rng, rates, cdm=True)
    if on_progress:
        on_progress(f"Đã chèn {len(truth):,} lỗi, gồm {len(dup):,} bản ghi trùng.")

    duplicate_count = len(dup)

    if not retain_intermediates:
        del clean

    full = pd.concat(
        [dirty, dup.drop(columns=["_dup_of"])],
        ignore_index=True
    )
    del dirty

    if not retain_intermediates:
        del dup
    full = full.sample(frac=1.0, random_state=seed, ignore_index=True)

    creat_vals = (
        (full["creatinine"] * CREAT_FACTOR).round(1)
        if cfg["creatinine_unit"] == "umol/L"
        else full["creatinine"].round(2)
    )
    icd_vals = (
        full["icd10"].astype(str).str.replace(".", "", regex=False)
        if cfg["dotless_icd"]
        else full["icd10"]
    )
    dfmt = cfg["date_format"]
    cols = cfg["columns"]

    raw_by_slot: dict[str, object] = {
        "source_record_id": full["record_id"],
        "person_source_value": full["patient_id"],
        "gender": _format_gender(full["sex"], cfg["gender_map"]),
        "year_of_birth": full["birth_year"],
        "event_date": _format_dates(full["admit_date"], dfmt),
        "condition_code": icd_vals,
        "condition_end_date": _format_dates(full["condition_end"], dfmt),
        "condition_concept_id": full["condition_concept_override"],
        "meas_lvef": full["lvef"],
        "meas_bnp": full["bnp"],
        "meas_nt_probnp": full["nt_probnp"],
        "meas_creatinine": creat_vals,
        "meas_potassium": full["potassium"],
        "meas_heart_rate": full["heart_rate"],
        "meas_systolic_bp": full["systolic_bp"],
        "meas_diastolic_bp": full["diastolic_bp"],
        "meas_lvef_range_low": full["lvef_range_low"],
        "meas_lvef_range_high": full["lvef_range_high"],
        "meas_creatinine_unit_col": full["creatinine_unit_override"],
        "drug_code": full["drug_code"],
        "drug_start_date": _format_dates(full["drug_start"], dfmt),
        "drug_end_date": _format_dates(full["drug_end"], dfmt),
        "drug_days_supply": full["drug_days_supply"],
    }

    frame_data = {cols[slot]: raw_by_slot[slot] for slot in cols}
    ward_col = cfg.get("include_ward_col")
    if ward_col:
        ward_choices = ["TM1", "CC", "HS"] if preset == "unseen_vn_abbrev" else ["Noi tim mach", "Cap cuu", "Hoi suc"]
        frame_data[ward_col] = rng.choice(ward_choices, size=len(full))

    df = pd.DataFrame(frame_data)

    slot_units = {
        "meas_lvef": "%",
        "meas_bnp": "pg/mL",
        "meas_nt_probnp": cfg["ntprobnp_unit"],
        "meas_creatinine": cfg["creatinine_unit"],
        "meas_potassium": cfg["potassium_unit"],
        "meas_heart_rate": cfg["heart_rate_unit"],
        "meas_systolic_bp": "mmHg",
        "meas_diastolic_bp": "mmHg",
    }
    date_slots = {"event_date", "condition_end_date", "drug_start_date", "drug_end_date"}

    gt_mapping: dict[str, dict] = {}
    for slot, col_name in cols.items():
        gt_mapping[col_name] = {
            "semantic_slot": slot,
            "unit": slot_units.get(slot),
            "date_format": dfmt if slot in date_slots else None,
            "gender_map": cfg["gender_map"] if slot == "gender" else None,
        }
    if ward_col:
        gt_mapping[ward_col] = {
            "semantic_slot": "unmapped_ignore",
            "unit": None,
            "date_format": None,
            "gender_map": None,
        }

    result = {
        "df": df,
        "truth": truth,
        "preset": preset,
        "ground_truth_mapping": gt_mapping,
    }

    if retain_intermediates:
        result.update(clean=clean, dup=dup)
    else:
        result["duplicate_count"] = duplicate_count

    return result
