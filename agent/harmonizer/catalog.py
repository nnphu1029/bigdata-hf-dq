"""Catalog of OMOP CDM 5.4 semantic slots, allowed units, and date/gender presets."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SlotSpec:
    slot: str
    target_table: str
    description_vi: str
    description_en: str
    unique_per_table: bool = True
    is_measurement: bool = False
    is_date: bool = False


SEMANTIC_SLOTS: tuple[SlotSpec, ...] = (
    SlotSpec(
        slot="source_record_id",
        target_table="cdm.condition_occurrence",
        description_vi="Mã bản ghi / mã lượt khám duy nhất của nguồn",
        description_en="Unique source record or encounter identifier",
    ),
    SlotSpec(
        slot="person_source_value",
        target_table="cdm.person",
        description_vi="Mã bệnh nhân định danh trong bệnh viện",
        description_en="Hospital patient identifier",
    ),
    SlotSpec(
        slot="gender",
        target_table="cdm.person",
        description_vi="Giới tính bệnh nhân (Nam/Nu, M/F, 1/2)",
        description_en="Patient biological sex or gender code",
    ),
    SlotSpec(
        slot="year_of_birth",
        target_table="cdm.person",
        description_vi="Năm sinh (số nguyên 4 chữ số, khoảng 1900-2026)",
        description_en="4-digit year of birth",
    ),
    SlotSpec(
        slot="birth_date",
        target_table="cdm.person",
        description_vi="Ngày tháng năm sinh đầy đủ (tách ra năm/tháng/ngày sinh)",
        description_en="Full date of birth (DD/MM/YYYY or YYYY-MM-DD)",
        is_date=True,
    ),
    SlotSpec(
        slot="care_site",
        target_table="cdm.person",
        description_vi="Mã bệnh viện hoặc cơ sở y tế cấp tổ chức (không phải khoa hay phòng ban điều trị nội bộ)",
        description_en="Institution-level hospital or healthcare facility care site identifier (NOT an internal clinical department or ward)",
    ),
    SlotSpec(
        slot="event_date",
        target_table="cdm.condition_occurrence",
        description_vi="Ngày nhập viện / ngày khám / ngày ghi nhận sự kiện lâm sàng chính",
        description_en="Primary encounter, admission, or measurement event date",
        is_date=True,
    ),
    SlotSpec(
        slot="condition_code",
        target_table="cdm.condition_occurrence",
        description_vi="Mã chẩn đoán bệnh (ICD-10 suy tim như I50.0, I50.9, I110)",
        description_en="Diagnosis code (ICD-10 such as I50.0, I50.9, I110)",
    ),
    SlotSpec(
        slot="condition_end_date",
        target_table="cdm.condition_occurrence",
        description_vi="Ngày kết thúc chẩn đoán / ngày ra viện",
        description_en="Condition end date or discharge date",
        is_date=True,
    ),
    SlotSpec(
        slot="condition_concept_id",
        target_table="cdm.condition_occurrence",
        description_vi="Mã concept_id OMOP chẩn đoán (thường để trống hoặc số nguyên lớn/âm test lỗi)",
        description_en="Optional OMOP condition_concept_id override integer",
    ),
    SlotSpec(
        slot="meas_lvef",
        target_table="cdm.measurement",
        description_vi="Chỉ số LVEF / Phân suất tống máu thất trái (% , khoảng ~10-80)",
        description_en="Left Ventricular Ejection Fraction (LVEF, %, typically 10-80)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_bnp",
        target_table="cdm.measurement",
        description_vi="Xét nghiệm BNP (pg/mL hoặc ng/L, thường vài chục đến vài nghìn)",
        description_en="B-type Natriuretic Peptide (BNP, pg/mL or ng/L)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_nt_probnp",
        target_table="cdm.measurement",
        description_vi="Xét nghiệm NT-proBNP (pg/mL hoặc ng/L, thường hàng trăm đến chục nghìn)",
        description_en="NT-proBNP biomarker (pg/mL or ng/L, typically hundreds to tens of thousands)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_creatinine",
        target_table="cdm.measurement",
        description_vi="Creatinine máu (mg/dL khoảng 0.4-6.0 hoặc umol/L khoảng 35-550)",
        description_en="Serum Creatinine (mg/dL ~0.4-6.0 or umol/L ~35-550)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_potassium",
        target_table="cdm.measurement",
        description_vi="Kali máu / Potassium (mmol/L hoặc mEq/L, khoảng hẹp ~2.8-6.5)",
        description_en="Serum Potassium (mmol/L or mEq/L, narrow range ~2.8-6.5)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_heart_rate",
        target_table="cdm.measurement",
        description_vi="Nhịp tim (/min hoặc bpm, khoảng ~45-150)",
        description_en="Heart rate (/min or bpm, typically 45-150)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_systolic_bp",
        target_table="cdm.measurement",
        description_vi="Huyết áp tâm thu (mmHg, luôn lớn hơn tâm trương, khoảng ~85-185)",
        description_en="Systolic blood pressure (mmHg, strictly > diastolic BP, ~85-185)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_diastolic_bp",
        target_table="cdm.measurement",
        description_vi="Huyết áp tâm trương (mmHg, luôn nhỏ hơn tâm thu, khoảng ~45-120)",
        description_en="Diastolic blood pressure (mmHg, strictly < systolic BP, ~45-120)",
        is_measurement=True,
    ),
    SlotSpec(
        slot="meas_lvef_range_low",
        target_table="cdm.measurement",
        description_vi="Ngưỡng dưới tham chiếu của LVEF",
        description_en="Lower reference range bound for LVEF",
    ),
    SlotSpec(
        slot="meas_lvef_range_high",
        target_table="cdm.measurement",
        description_vi="Ngưỡng trên tham chiếu của LVEF",
        description_en="Upper reference range bound for LVEF",
    ),
    SlotSpec(
        slot="meas_creatinine_unit_col",
        target_table="cdm.measurement",
        description_vi="Cột ghi đè đơn vị của Creatinine (thường rỗng hoặc nhãn đơn vị lỗi)",
        description_en="Optional column overriding Creatinine unit_source_value",
    ),
    SlotSpec(
        slot="drug_code",
        target_table="cdm.drug_exposure",
        description_vi="Mã thuốc / tên thuốc điều trị suy tim",
        description_en="Medication code or source drug label",
    ),
    SlotSpec(
        slot="drug_start_date",
        target_table="cdm.drug_exposure",
        description_vi="Ngày bắt đầu dùng thuốc",
        description_en="Drug exposure start date",
        is_date=True,
    ),
    SlotSpec(
        slot="drug_end_date",
        target_table="cdm.drug_exposure",
        description_vi="Ngày kết thúc dùng thuốc",
        description_en="Drug exposure end date",
        is_date=True,
    ),
    SlotSpec(
        slot="drug_days_supply",
        target_table="cdm.drug_exposure",
        description_vi="Số ngày cấp / dùng thuốc (thường 7, 14, 28, 30)",
        description_en="Days of drug supply (e.g., 7, 14, 28, 30)",
    ),
    SlotSpec(
        slot="drug_quantity",
        target_table="cdm.drug_exposure",
        description_vi="Số lượng thuốc cấp phát",
        description_en="Dispensed drug quantity",
    ),
    SlotSpec(
        slot="drug_refills",
        target_table="cdm.drug_exposure",
        description_vi="Số lần cấp lại thuốc",
        description_en="Number of drug refills",
    ),
    SlotSpec(
        slot="unmapped_ignore",
        target_table="UNMAPPED",
        description_vi="Cột hành chính, khoa hoặc phòng ban điều trị nội bộ, ghi chú tự do không thuộc 4 bảng OMOP mục tiêu",
        description_en="Administrative metadata, internal hospital department/ward, free-text notes, or other columns outside the 4 target OMOP CDM tables (ignore)",
        unique_per_table=False,
    ),
)

SLOT_BY_NAME: dict[str, SlotSpec] = {spec.slot: spec for spec in SEMANTIC_SLOTS}
ALL_SLOT_NAMES: tuple[str, ...] = tuple(spec.slot for spec in SEMANTIC_SLOTS)
UNIQUE_SLOT_NAMES: tuple[str, ...] = tuple(spec.slot for spec in SEMANTIC_SLOTS if spec.unique_per_table)

# Must stay aligned with config/measurement_definitions.csv and config/unit_mapping.csv!
MEASUREMENT_SLOT_META: dict[str, dict] = {
    "meas_lvef": {
        "label": "LVEF",
        "default_unit": "%",
        "allowed_units": ("%",),
        "range_low_slot": "meas_lvef_range_low",
        "range_high_slot": "meas_lvef_range_high",
    },
    "meas_bnp": {
        "label": "BNP",
        "default_unit": "pg/mL",
        "allowed_units": ("pg/mL", "ng/L"),
    },
    "meas_nt_probnp": {
        "label": "NT-proBNP",
        "default_unit": "pg/mL",
        "allowed_units": ("pg/mL", "ng/L"),
    },
    "meas_creatinine": {
        "label": "Creatinine",
        "default_unit": "mg/dL",
        "allowed_units": ("mg/dL", "umol/L"),
        "unit_col_slot": "meas_creatinine_unit_col",
    },
    "meas_potassium": {
        "label": "Potassium",
        "default_unit": "mmol/L",
        "allowed_units": ("mmol/L", "mEq/L"),
    },
    "meas_heart_rate": {
        "label": "Heart rate",
        "default_unit": "/min",
        "allowed_units": ("/min", "bpm"),
    },
    "meas_systolic_bp": {
        "label": "Systolic BP",
        "default_unit": "mmHg",
        "allowed_units": ("mmHg",),
    },
    "meas_diastolic_bp": {
        "label": "Diastolic BP",
        "default_unit": "mmHg",
        "allowed_units": ("mmHg",),
    },
}

UNIT_CANONICAL_SPELLING: dict[str, str] = {
    "%": "%",
    "pct": "%",
    "percent": "%",
    "pg/ml": "pg/mL",
    "ng/l": "ng/L",
    "mg/dl": "mg/dL",
    "umol/l": "umol/L",
    "µmol/l": "umol/L",
    "μmol/l": "umol/L",
    "mcmol/l": "umol/L",
    "mmol/l": "mmol/L",
    "meq/l": "mEq/L",
    "/min": "/min",
    "bpm": "bpm",
    "beats/min": "/min",
    "mmhg": "mmHg",
}

DATE_FORMAT_CHOICES: tuple[str, ...] = ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY")
GENDER_MAP_PRESETS: tuple[str, ...] = ("M_F", "NAM_NU", "NUM_1_2", "NUM_0_1", "AUTO")
ALL_ALLOWED_UNITS: tuple[str, ...] = (
    "%",
    "pg/mL",
    "ng/L",
    "mg/dL",
    "umol/L",
    "mmol/L",
    "mEq/L",
    "/min",
    "bpm",
    "mmHg",
)


def normalize_ascii_unit(unit: str | None) -> str | None:
    """Normalize unit spelling to exact ASCII strings in config/unit_mapping.csv."""
    if unit is None:
        return None
    text = str(unit).strip()
    if not text or text.lower() in {"null", "none", "nan"}:
        return None
    return UNIT_CANONICAL_SPELLING.get(text.lower(), text)
