"""Offline calibrated statistical + regex + generic token System-1 baseline."""
from __future__ import annotations

import math
import re
import time

from ..catalog import (
    ALL_ALLOWED_UNITS,
    ALL_SLOT_NAMES,
    DATE_FORMAT_CHOICES,
    MEASUREMENT_SLOT_META,
    SLOT_BY_NAME,
)
from ..models import ColumnProfile, DecisionQuestion, TableProfile
from .base import DecisionResult

# Generic English & full Vietnamese field tokens ONLY (never hardcode unseen abbreviations).
_NAME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "source_record_id": ("record_id", "ma_ban_ghi", "encounter_id", "visit_id", "id"),
    "person_source_value": ("patient_id", "person_id", "ma_bn", "benh_nhan", "pid"),
    "gender": ("gender", "sex", "gioi_tinh"),
    "year_of_birth": ("birth_year", "year_of_birth", "nam_sinh", "yob"),
    "birth_date": ("birth_date", "dob", "ngay_sinh"),
    "care_site": ("hospital", "care_site", "benh_vien", "site"),
    "event_date": ("admit", "admission", "ngay_nhap", "event_date", "visit_date"),
    "condition_code": ("icd", "icd10", "dx_code", "chan_doan", "diagnosis"),
    "condition_end_date": ("condition_end", "ngay_ket_thuc_benh", "dx_end"),
    "condition_concept_id": ("condition_concept", "concept_override", "dx_cid"),
    "meas_lvef": ("lvef", "ejection", "ef_pct", "ef"),
    "meas_bnp": ("bnp",),
    "meas_nt_probnp": ("nt_probnp", "ntprobnp", "pro_bnp"),
    "meas_creatinine": ("creatinine", "creat"),
    "meas_potassium": ("potassium", "kali", "k_mmol"),
    "meas_heart_rate": ("heart_rate", "pulse", "hr"),
    "meas_systolic_bp": ("systolic", "sbp", "tam_thu"),
    "meas_diastolic_bp": ("diastolic", "dbp", "tam_truong"),
    "meas_lvef_range_low": ("range_low", "ref_low", "ef_lo"),
    "meas_lvef_range_high": ("range_high", "ref_high", "ef_hi"),
    "meas_creatinine_unit_col": ("unit_override", "creat_unit"),
    "drug_code": ("drug_code", "ma_thuoc", "medication", "rx_code"),
    "drug_start_date": ("drug_start", "rx_start", "bat_dau_thuoc"),
    "drug_end_date": ("drug_end", "rx_end", "ket_thuc_thuoc"),
    "drug_days_supply": ("days_supply", "rx_days", "so_ngay_dung"),
    "drug_quantity": ("quantity", "so_luong"),
    "drug_refills": ("refills", "cap_lai"),
    "unmapped_ignore": ("khoa_dieu_tri", "department", "ward", "note", "ghi_chu"),
}


def _name_match_score(col_name: str, slot: str) -> float:
    low = re.sub(r"[^a-z0-9]+", "_", col_name.lower()).strip("_")
    tokens = set(low.split("_"))
    best = 0.0
    for kw in _NAME_KEYWORDS.get(slot, ()):
        if low == kw:
            best = max(best, 4.2)
        elif kw in low and len(kw) >= 3:
            # Avoid matching 'bnp' inside 'nt_probnp' as strongly as exact 'ntprobnp'.
            if slot == "meas_bnp" and ("pro" in low or "nt" in low):
                continue
            best = max(best, 3.2)
        elif kw in tokens:
            best = max(best, 2.8)
    # Unit hints inside column name
    if slot == "meas_lvef" and "ef" in tokens:
        best = max(best, 3.4)
    return best


def _softmax(logits: dict[str, float], temp: float = 1.0) -> dict[str, float]:
    if not logits:
        return {}
    max_v = max(logits.values())
    exps = {k: math.exp((v - max_v) / max(0.05, temp)) for k, v in logits.items()}
    total = sum(exps.values()) or 1.0
    return {k: v / total for k, v in exps.items()}


def _gauss_bonus(val: float, center: float, spread: float, weight: float = 2.0) -> float:
    z = (val - center) / max(1e-6, spread)
    return weight * math.exp(-0.5 * z * z)


class HeuristicDecisionBackend:
    """Offline calibrated statistical + regex + name-token scorer."""

    name = "heuristic"

    def score_table(self, profile: TableProfile, questions: dict[str, DecisionQuestion]) -> DecisionResult:
        t0 = time.perf_counter()
        bp_highs = {p["higher"] for p in profile.pairwise_hints.get("bp_pairs", [])}
        bp_lows = {p["lower"] for p in profile.pairwise_hints.get("bp_pairs", [])}
        range_lows = {p["low"] for p in profile.pairwise_hints.get("range_pairs", [])}
        range_highs = {p["high"] for p in profile.pairwise_hints.get("range_pairs", [])}
        ordered_early = {p["earlier"] for p in profile.pairwise_hints.get("date_pairs", []) if p.get("relation") == "ordered"}
        ordered_late = {p["later"] for p in profile.pairwise_hints.get("date_pairs", []) if p.get("relation") == "ordered"}

        slot_probs: dict[str, dict[str, float]] = {}
        unit_probs: dict[str, dict[str, float]] = {}
        date_probs: dict[str, dict[str, float]] = {}
        gender_probs: dict[str, dict[str, float]] = {}

        for col in profile.columns:
            logits = {s: 0.0 for s in ALL_SLOT_NAMES}
            for slot in ALL_SLOT_NAMES:
                logits[slot] += _name_match_score(col.name, slot)

            dtype = col.inferred_dtype
            stats = col.numeric_stats or {}
            rx = col.regex_rates
            tops_low = {v.lower() for v in col.top_values}

            if dtype == "empty":
                # Empty column could be an optional override or unmapped.
                logits["meas_creatinine_unit_col"] += 1.6
                logits["condition_concept_id"] += 1.4
                logits["condition_end_date"] += 1.2
                logits["unmapped_ignore"] += 1.5
            elif dtype == "date":
                for dslot in ("event_date", "condition_end_date", "drug_start_date", "drug_end_date", "birth_date"):
                    logits[dslot] += 3.2
                if col.null_rate > 0.85:
                    logits["condition_end_date"] += 2.4
                elif col.null_rate > 0.15:
                    logits["drug_end_date"] += 2.0
                else:
                    logits["event_date"] += 1.4
                    logits["drug_start_date"] += 1.3
                if col.name in ordered_early:
                    logits["drug_start_date"] += 0.8
                    logits["event_date"] += 0.8
                if col.name in ordered_late:
                    logits["drug_end_date"] += 1.5
            elif dtype in ("numeric", "integer"):
                med = stats.get("median", 0.0)
                p95 = stats.get("p95", 0.0)
                mx = stats.get("max", 0.0)
                mn = stats.get("min", 0.0)
                int_r = col.int_ratio

                if rx.get("year_4d", 0.0) >= 0.90 and 1920 <= med <= 2015:
                    logits["year_of_birth"] += 4.6
                if col.null_rate > 0.80 and int_r >= 0.95 and (mn < 0 or mx > 1_000_000):
                    logits["condition_concept_id"] += 4.2
                if col.name in range_lows and col.unique_count <= 5:
                    logits["meas_lvef_range_low"] += 3.6
                if col.name in range_highs and col.unique_count <= 5:
                    logits["meas_lvef_range_high"] += 3.6

                # Categorical small integer: gender 1/2 or drug_days_supply {7,14,28}
                if col.unique_count <= 4 and tops_low <= {"1", "2", "1.0", "2.0"}:
                    logits["gender"] += 4.3
                if col.unique_count <= 8 and int_r >= 0.95 and tops_low & {"7", "14", "28", "30", "7.0", "14.0", "28.0"}:
                    logits["drug_days_supply"] += 3.9

                # Measurements by distribution (intentionally modest weights so blind/unseen triggers escalation)
                if 15 <= med <= 60 and p95 <= 80 and mn >= 5:
                    logits["meas_lvef"] += _gauss_bonus(med, 38.0, 12.0, 2.5)
                if 2.5 <= med <= 6.8 and p95 <= 7.5 and mn >= 1.5 and int_r < 0.4:
                    logits["meas_potassium"] += _gauss_bonus(med, 4.3, 0.8, 3.0)
                if 0.4 <= med <= 3.5 and p95 <= 6.5 and mn >= 0.2 and int_r < 0.4:
                    logits["meas_creatinine"] += _gauss_bonus(med, 1.3, 0.9, 2.8)
                if 45 <= med <= 240 and p95 >= 110 and mx >= 180 and p95 <= 1200:
                    logits["meas_creatinine"] += _gauss_bonus(med, 108.0, 45.0, 2.3)
                if 100 <= med <= 1500 and p95 >= 400 and mx <= 8000:
                    logits["meas_bnp"] += _gauss_bonus(med, 260.0, 180.0, 2.0)
                if med >= 500 and p95 >= 2000:
                    logits["meas_nt_probnp"] += 2.8
                if 55 <= med <= 110 and 40 <= mn <= 65 and mx <= 165:
                    logits["meas_heart_rate"] += _gauss_bonus(med, 78.0, 10.0, 2.1)
                if 95 <= med <= 160 and p95 >= 135:
                    logits["meas_systolic_bp"] += _gauss_bonus(med, 125.0, 14.0, 2.1)
                if 55 <= med <= 100 and p95 <= 120:
                    logits["meas_diastolic_bp"] += _gauss_bonus(med, 78.0, 10.0, 2.0)
                if col.name in bp_highs:
                    logits["meas_systolic_bp"] += 2.2
                if col.name in bp_lows:
                    logits["meas_diastolic_bp"] += 1.8
            elif dtype == "categorical":
                if col.unique_count <= 4 and (tops_low & {"nam", "nu", "m", "f", "1", "2"}):
                    logits["gender"] += 4.5
                elif rx.get("unit_token", 0.0) > 0.01 or (col.null_rate > 0.85 and "demo_unmapped_unit" in tops_low):
                    logits["meas_creatinine_unit_col"] += 3.8
                elif any("drug" in v for v in tops_low):
                    logits["drug_code"] += 3.8
                elif rx.get("icd10", 0.0) >= 0.40:
                    logits["condition_code"] += 3.6
                else:
                    logits["unmapped_ignore"] += 2.2
            else:  # text
                if rx.get("icd10", 0.0) >= 0.50:
                    logits["condition_code"] += 4.4
                elif any("drug" in v for v in tops_low) or (col.null_rate > 0.15 and col.unique_count <= 20):
                    logits["drug_code"] += 3.0
                elif col.unique_ratio >= 0.85 and rx.get("has_alpha", 0.0) >= 0.5:
                    logits["source_record_id"] += 3.2
                    logits["person_source_value"] += 1.4
                elif 0.10 <= col.unique_ratio < 0.85 and rx.get("has_alpha", 0.0) >= 0.5:
                    logits["person_source_value"] += 3.2
                    logits["source_record_id"] += 1.2
                else:
                    logits["unmapped_ignore"] += 2.0

            slot_probs[col.name] = _softmax(logits, temp=1.15)
            unit_probs[col.name] = self._score_units(col)
            date_probs[col.name] = self._score_date_formats(col)
            gender_probs[col.name] = self._score_gender_map(col)

        _ = questions
        return DecisionResult(
            slot_probs=slot_probs,
            unit_probs=unit_probs,
            date_probs=date_probs,
            gender_probs=gender_probs,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            backend_name=self.name,
        )

    def _score_units(self, col: ColumnProfile) -> dict[str, float]:
        low = col.name.lower()
        stats = col.numeric_stats or {}
        med = stats.get("median", 0.0)
        p95 = stats.get("p95", 0.0)
        logits = {u: 0.0 for u in ALL_ALLOWED_UNITS}
        if "umol" in low or ("creat" in low and med > 20) or (20 < med < 600 and p95 > 80):
            logits["umol/L"] += 3.0
        if "mgdl" in low or "mg_dl" in low or (0.3 <= med <= 8.0):
            logits["mg/dL"] += 2.5
        if "ngl" in low or "ng_l" in low:
            logits["ng/L"] += 2.5
        if "pgml" in low or "pg_ml" in low:
            logits["pg/mL"] += 2.5
        if "meq" in low:
            logits["mEq/L"] += 2.8
        if "mmol" in low or (2.5 <= med <= 7.0):
            logits["mmol/L"] += 1.8
        if "bpm" in low:
            logits["bpm"] += 2.5
        if "_min" in low or "/min" in low:
            logits["/min"] += 2.2
        if "pct" in low or "%" in low:
            logits["%"] += 2.5
        if "mmhg" in low:
            logits["mmHg"] += 2.5
        return _softmax(logits, temp=1.0)

    def _score_date_formats(self, col: ColumnProfile) -> dict[str, float]:
        rx = col.regex_rates
        logits = {fmt: 0.0 for fmt in DATE_FORMAT_CHOICES}
        if rx.get("date_ymd", 0.0) >= 0.5:
            logits["YYYY-MM-DD"] += 5.0
        if rx.get("date_slash", 0.0) >= 0.5:
            if rx.get("date_mdy_only", 0.0) > rx.get("date_dmy_only", 0.0):
                logits["MM/DD/YYYY"] += 4.5
            else:
                logits["DD/MM/YYYY"] += 4.5
        return _softmax(logits, temp=1.0)

    def _score_gender_map(self, col: ColumnProfile) -> dict[str, float]:
        tops = {v.lower() for v in col.top_values}
        logits = {"M_F": 0.0, "NAM_NU": 0.0, "NUM_1_2": 0.0, "NUM_0_1": 0.0}
        if tops & {"nam", "nu", "nữ"}:
            logits["NAM_NU"] += 5.0
        elif tops & {"m", "f"}:
            logits["M_F"] += 5.0
        elif tops <= {"1", "2", "1.0", "2.0"} and tops:
            logits["NUM_1_2"] += 5.0
        elif tops <= {"0", "1", "0.0", "1.0"} and tops:
            logits["NUM_0_1"] += 4.5
        return _softmax(logits, temp=1.0)


_UNIT_CRITERIA: dict[str, str] = {
    "%": "Percentage (0-100%, e.g., LVEF ejection fraction)",
    "pg/mL": "Picograms per milliliter (BNP or NT-proBNP)",
    "ng/L": "Nanograms per liter (BNP or NT-proBNP)",
    "mg/dL": "Milligrams per deciliter (Creatinine ~0.4-6.0)",
    "umol/L": "Micromoles per liter (Creatinine ~35-550)",
    "mmol/L": "Millimoles per liter (Potassium ~2.5-7.0)",
    "mEq/L": "Milliequivalents per liter (Potassium ~2.5-7.0)",
    "/min": "Per minute (Heart rate ~45-150)",
    "bpm": "Beats per minute (Heart rate ~45-150)",
    "mmHg": "Millimeters of mercury (Systolic or Diastolic BP)",
}

_DATE_CRITERIA: dict[str, str] = {
    "YYYY-MM-DD": "ISO 8601 format YYYY-MM-DD",
    "DD/MM/YYYY": "Day-first DD/MM/YYYY (common in Vietnam/Europe)",
    "MM/DD/YYYY": "Month-first MM/DD/YYYY (US style)",
}

_GENDER_CRITERIA: dict[str, str] = {
    "M_F": "Letters M / F",
    "NAM_NU": "Vietnamese Nam / Nu",
    "NUM_1_2": "Numeric 1 (Male) / 2 (Female)",
    "NUM_0_1": "Numeric 0 / 1",
}


def build_default_questions(profile: TableProfile) -> dict[str, DecisionQuestion]:
    """Build standard System-1 choice questions for one profiled table."""
    slot_criteria = {s: SLOT_BY_NAME[s].description_en for s in ALL_SLOT_NAMES}
    unit_criteria = {u: _UNIT_CRITERIA.get(u, u) for u in ALL_ALLOWED_UNITS}
    date_criteria = {d: _DATE_CRITERIA.get(d, d) for d in DATE_FORMAT_CHOICES}

    questions: dict[str, DecisionQuestion] = {}
    for col in profile.columns:
        questions[f"slot::{col.name}"] = DecisionQuestion(
            name=f"slot::{col.name}",
            qtype="choice",
            instructions=f"Which OMOP semantic slot does source column '{col.name}' map to?",
            options=list(ALL_SLOT_NAMES),
            criteria=slot_criteria,
        )
        if col.inferred_dtype in ("numeric", "integer"):
            questions[f"unit::{col.name}"] = DecisionQuestion(
                name=f"unit::{col.name}",
                qtype="choice",
                instructions=f"If '{col.name}' is a lab measurement, what is its source unit?",
                options=list(ALL_ALLOWED_UNITS),
                criteria=unit_criteria,
            )
        if col.inferred_dtype == "date":
            questions[f"date::{col.name}"] = DecisionQuestion(
                name=f"date::{col.name}",
                qtype="choice",
                instructions=f"What date format is used in column '{col.name}'?",
                options=list(DATE_FORMAT_CHOICES),
                criteria=date_criteria,
            )
        if col.unique_count <= 5:
            questions[f"gender::{col.name}"] = DecisionQuestion(
                name=f"gender::{col.name}",
                qtype="choice",
                instructions=f"If '{col.name}' is gender, which code map applies?",
                options=["M_F", "NAM_NU", "NUM_1_2", "NUM_0_1"],
                criteria=_GENDER_CRITERIA,
            )
    return questions
