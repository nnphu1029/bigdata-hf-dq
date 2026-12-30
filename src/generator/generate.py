"""
Sinh dữ liệu suy tim giả lập cho 3 bệnh viện (3 quy ước khác nhau),
chèn lỗi có chủ đích và xuất nhãn thật (ground truth).

Chạy:  python src/generator/generate.py --n 100000 --seed 42 --out data/n100k
"""
import argparse, os, json
import numpy as np
import pandas as pd

CREAT_FACTOR = 88.4  # mg/dL -> umol/L
VALID_ICD = np.array(["I50.0", "I50.1", "I50.9", "I11.0", "I13.0"])
INVALID_ICD = np.array(["I5O.9", "I50.99", "X50.9", "I5.09", "150.9"])
ROMAN = {1: "I", 2: "II", 3: "III", 4: "IV"}

# tỷ lệ lỗi (trên số dòng gốc); có thể chỉnh
ERROR_RATES = {
    "missing": 0.020,
    "range": 0.010,
    "unit": 0.015,
    "temporal": 0.010,
    "coding": 0.010,
    "outlier": 0.010,
    "duplicate": 0.010,
}


def make_clean(n, rng, *, cdm=False):
    hosp = rng.choice(["A", "B", "C"], size=n, p=[0.40, 0.35, 0.25])
    idx = np.arange(1, n + 1)
    age = rng.integers(40, 91, n)
    year = 2025 - age
    lvef = np.clip(rng.normal(38, 12, n), 10, 72).round(0)
    # NT-proBNP: lệch phải, cao hơn khi LVEF thấp
    base = np.exp(rng.normal(7.0, 1.0, n)) * (1 + (45 - lvef).clip(0) / 30)
    ntp = base.round(0)
    # NYHA tương quan với NT-proBNP
    if n == 1:
        q = np.full(1, 2, dtype=int)
    else:
        q = pd.qcut(
            pd.Series(ntp).rank(method="first"),
            4, labels=[1, 2, 3, 4]
        ).astype(int).values
    flip = rng.random(n) < 0.2
    nyha = np.clip(q + np.where(flip, rng.integers(-1, 2, n), 0), 1, 4)
    creat = np.clip(rng.lognormal(0.2, 0.35, n), 0.4, 6.0).round(2)  # mg/dL
    kali = np.clip(rng.normal(4.3, 0.5, n), 2.8, 6.5).round(1)
    admit = pd.to_datetime("2022-01-01") + pd.to_timedelta(rng.integers(0, 365 * 4, n), unit="D")
    discharge = admit + pd.to_timedelta(rng.integers(3, 15, n), unit="D")
    dies = rng.random(n) < 0.08
    death = pd.Series(pd.NaT, index=range(n), dtype="datetime64[ns]")
    death[dies] = discharge[dies] + pd.to_timedelta(rng.integers(1, 365, dies.sum()), unit="D")
    df = pd.DataFrame({
        "hospital": hosp,
        "record_id": [f"{h}-{i:07d}" for h, i in zip(hosp, idx)],
        "patient_id": [f"{h}P{i:07d}" for h, i in zip(hosp, idx)],
        "sex": rng.choice(["M", "F"], n, p=[0.55, 0.45]),
        "birth_year": year,
        "admit_date": admit.values,
        "discharge_date": discharge.values,
        "death_date": death.values,
        "icd10": rng.choice(VALID_ICD, n, p=[0.1, 0.15, 0.55, 0.1, 0.1]),
        "lvef": lvef,
        "nt_probnp": ntp,
        "creatinine": creat,   # chuẩn nội bộ: mg/dL
        "potassium": kali,
        "nyha": nyha,
    })
    if cdm:
        add_cdm_events(df, rng)
    return df


def add_cdm_events(df, rng):
    from dotenv import load_dotenv
    from hf_omop_demo.settings import DQSettings

    load_dotenv()
    settings = DQSettings.from_env()
    indices = np.arange(len(df))
    patient_anchor = (indices // 3) * 3
    phase = indices % 3
    for column in ("hospital", "sex", "birth_year"):
        df[column] = df[column].to_numpy()[patient_anchor]
    df["record_id"] = [f"{hospital}-{i + 1:07d}" for i, hospital in zip(indices, df["hospital"])]
    df["patient_id"] = [f"{hospital}P{anchor // 3 + 1:07d}" for anchor, hospital in zip(patient_anchor, df["hospital"])]

    def sample(start, end, count, phase):
        days = (end - start).days + 1
        if phase == 0:
            lo, hi = 0, days
        else:
            days = min(days, 180)
            lo, hi = (days // 2, days) if phase == 2 else (0, max(1, days // 2))
        return pd.Timestamp(start) + pd.to_timedelta(rng.integers(lo, hi, count), unit="D")

    for index, start, end in (
        (0, settings.reference_start, settings.reference_end),
        (1, settings.current_start, settings.current_end),
        (2, settings.current_start, settings.current_end),
    ):
        mask = phase == index
        df.loc[mask, "admit_date"] = sample(start, end, int(mask.sum()), index)
    df["discharge_date"] = df["admit_date"] + pd.Timedelta(days=3)
    df["death_date"] = pd.NaT
    df["_current_period"] = phase != 0

    n = len(df)
    df["bnp"] = (df["nt_probnp"] / rng.uniform(3, 7, n)).round(1)
    df["heart_rate"] = rng.normal(78, 11, n).clip(45, 120).round(0)
    df["systolic_bp"] = rng.normal(125, 15, n).clip(85, 175).round(0)
    df["diastolic_bp"] = (df["systolic_bp"] * rng.uniform(0.52, 0.71, n)).round(0)
    df["lvef_range_low"] = 10
    df["lvef_range_high"] = 80
    df["condition_end"] = pd.NaT
    df["condition_concept_override"] = pd.Series(pd.NA, index=df.index, dtype="Int64")
    df["creatinine_unit_override"] = ""
    df["drug_code"] = np.where(rng.random(n) < 0.7, rng.choice(["DEMO_DRUG_1", "DEMO_DRUG_2", "DEMO_DRUG_3"], n), "")
    has_drug = df["drug_code"].ne("")
    drug_days = rng.choice([7, 14, 28], n)

    df["drug_start"] = df["admit_date"].where(has_drug)
    df["drug_days_supply"] = (
        pd.Series(drug_days, index=df.index, dtype="Int64")
        .where(has_drug)
    )
    df["drug_end"] = (
        df["admit_date"] + pd.to_timedelta(drug_days - 1, unit="D")
    ).where(has_drug)


def inject_errors(clean, rng, rates=None, *, cdm=False):
    """Trả về (dữ liệu có lỗi, bảng ground_truth, các dòng trùng).

    rates: dict {loại lỗi: tỷ lệ trên số dòng gốc}. Loại lỗi không có trong dict
    thì tỷ lệ bằng 0 (không chèn). Mặc định dùng ERROR_RATES.
    """
    rates = ERROR_RATES if rates is None else rates
    df = clean.copy()
    df["_unit_err"] = False
    n = len(df)
    truth = []
    used = np.zeros(n, dtype=bool)

    def pick_count(count, eligible=True):
        free = np.where(~used & eligible)[0]
        k = min(count, len(free))
        sel = rng.choice(free, k, replace=False)
        used[sel] = True
        return sel

    def pick(rate, eligible=True):
        return pick_count(int(n * rate), eligible)

    def log(sel, etype, field):
        truth.append(pd.DataFrame({
            "record_id": df.loc[sel, "record_id"].values,
            "error_type": etype, "field": field}))

    s = pick(rates.get("missing", 0))
    half = len(s) // 2
    df.loc[s[:half], "lvef"] = np.nan;       log(s[:half], "missing", "lvef")
    df.loc[s[half:], "nt_probnp"] = np.nan;  log(s[half:], "missing", "nt_probnp")

    s = pick(rates.get("range", 0))
    df.loc[s, "lvef"] = rng.integers(101, 200, len(s)).astype(float); log(s, "range", "lvef")

    s = pick(rates.get("unit", 0))
    if cdm:
        df.loc[s, "creatinine_unit_override"] = "DEMO_UNMAPPED_UNIT"
    else:
        df.loc[s, "_unit_err"] = True
    log(s, "unit", "creatinine")

    if cdm:
        requested = min(
            int(n * rates.get("temporal", 0)),
            int((~used).sum()),
        )

        b = pick_count(
            requested - requested // 2,
            df["drug_start"].notna().to_numpy(),
        )
        a = pick_count(requested - len(b))

        df.loc[a, "condition_end"] = df.loc[a, "admit_date"] - pd.Timedelta(days=1)
        original_start = df.loc[b, "drug_start"].copy()
        df.loc[b, "drug_start"] = df.loc[b, "drug_end"]
        df.loc[b, "drug_end"] = original_start

        log(a, "temporal", "condition_end_date")
        log(b, "temporal", "drug_exposure_end_date")
    else:
        s = pick(rates.get("temporal", 0))
        h = len(s) // 2
        a, b = s[:h], s[h:]
        df.loc[a, "discharge_date"] = df.loc[a, "admit_date"] - pd.to_timedelta(rng.integers(1, 10, len(a)), unit="D")
        log(a, "temporal", "discharge_date")
        df.loc[b, "death_date"] = df.loc[b, "admit_date"] - pd.to_timedelta(rng.integers(1, 100, len(b)), unit="D")
        log(b, "temporal", "death_date")

    s = pick(rates.get("coding", 0))
    if cdm:
        df.loc[s, "condition_concept_override"] = -1
        log(s, "coding", "condition_concept_id")
    else:
        df.loc[s, "icd10"] = rng.choice(INVALID_ICD, len(s))
        log(s, "coding", "icd10")

    s = pick(rates.get("outlier", 0), df["_current_period"].to_numpy() if cdm else True)
    if cdm:
        df.loc[s, "nt_probnp"] = rng.integers(30_000, 55_000, len(s)).astype(float)
        df.loc[s, "heart_rate"] = 145
    else:
        df.loc[s, "nt_probnp"] = rng.integers(5, 40, len(s)).astype(float)
        df.loc[s, "nyha"] = 4
    df.loc[s, "lvef"] = rng.integers(10, 25, len(s)).astype(float)
    log(s, "outlier", "nt_probnp")

    # trùng lặp: sao chép dòng sạch sang record_id mới (cùng bệnh viện)
    free = np.where(~used)[0]
    k = min(int(n * rates.get("duplicate", 0)), len(free))
    src = rng.choice(free, k, replace=False)
    dup = df.loc[src].copy()
    dup["record_id"] = [f"{h}-D{i:06d}" for h, i in zip(dup["hospital"], range(1, k + 1))]
    dup["_dup_of"] = df.loc[src, "record_id"].values
    truth.append(pd.DataFrame({"record_id": dup["record_id"].values,
                               "error_type": "duplicate", "field": "record"}))
    truth = pd.concat(truth, ignore_index=True)
    return df, truth, dup


def to_hospital_formats(df, dup, *, cdm=False):
    full = pd.concat([df, dup.drop(columns=["_dup_of"])], ignore_index=True)
    full = full.sample(frac=1.0, random_state=1).reset_index(drop=True)
    out = {}

    # Bệnh viện A: CSV, ngày dd/mm/yyyy, creatinine mg/dL, NYHA chữ La Mã
    a = full[full.hospital == "A"]
    creat_a = np.where(a["_unit_err"], a["creatinine"] * CREAT_FACTOR, a["creatinine"])
    out["hospital_a"] = pd.DataFrame({
        "ma_ban_ghi": a["record_id"], "ma_bn": a["patient_id"],
        "gioi_tinh": a["sex"].map({"M": "Nam", "F": "Nu"}), "nam_sinh": a["birth_year"],
        "ngay_nhap": a["admit_date"].dt.strftime("%d/%m/%Y"),
        "ngay_ra": a["discharge_date"].dt.strftime("%d/%m/%Y"),
        "ngay_tu_vong": a["death_date"].dt.strftime("%d/%m/%Y"),
        "icd10": a["icd10"], "lvef_pct": a["lvef"], "nt_probnp_pgml": a["nt_probnp"],
        "creatinine_mgdl": creat_a.round(2), "kali": a["potassium"],
        "nyha": a["nyha"].map(ROMAN)})

    # Bệnh viện B: ngày ISO, creatinine µmol/L, NYHA số, giới M/F
    b = full[full.hospital == "B"]
    creat_b = np.where(b["_unit_err"], b["creatinine"], b["creatinine"] * CREAT_FACTOR)
    out["hospital_b"] = pd.DataFrame({
        "record_id": b["record_id"], "patient_id": b["patient_id"], "sex": b["sex"],
        "birth_year": b["birth_year"],
        "admit_dt": b["admit_date"].dt.strftime("%Y-%m-%d"),
        "discharge_dt": b["discharge_date"].dt.strftime("%Y-%m-%d"),
        "death_dt": b["death_date"].dt.strftime("%Y-%m-%d"),
        "dx_code": b["icd10"], "ef": b["lvef"], "ntprobnp_ngl": b["nt_probnp"],
        "creat_umol": creat_b.round(1), "k_mmol": b["potassium"], "nyha_class": b["nyha"]})

    # Bệnh viện C: JSON lines, giới 1/2, ngày ISO, mã ICD không dấu chấm
    c = full[full.hospital == "C"]
    creat_c = np.where(c["_unit_err"], c["creatinine"] * CREAT_FACTOR, c["creatinine"])
    out["hospital_c"] = pd.DataFrame({
        "id": c["record_id"], "pid": c["patient_id"],
        "gender": c["sex"].map({"M": 1, "F": 2}), "yob": c["birth_year"],
        "admission": c["admit_date"].dt.strftime("%Y-%m-%d"),
        "discharge": c["discharge_date"].dt.strftime("%Y-%m-%d"),
        "death": c["death_date"].dt.strftime("%Y-%m-%d"),
        "icd": c["icd10"].str.replace(".", "", regex=False),
        "lvef": c["lvef"], "ntprobnp": c["nt_probnp"],
        "creat": creat_c.round(2), "potassium": c["potassium"], "nyha": c["nyha"]})
    if cdm:
        for name, source in (("hospital_a", a), ("hospital_b", b), ("hospital_c", c)):
            for field in ("bnp", "heart_rate", "systolic_bp", "diastolic_bp", "lvef_range_low", "lvef_range_high",
                          "creatinine_unit_override",
                          "condition_concept_override", "drug_code", "drug_days_supply"):
                out[name][field] = source[field]
            out[name]["condition_end"] = source["condition_end"].dt.strftime("%Y-%m-%d")
            out[name]["drug_start"] = source["drug_start"].dt.strftime("%Y-%m-%d")
            out[name]["drug_end"] = source["drug_end"].dt.strftime("%Y-%m-%d")
    return out


def build_dataset(n, seed=42, rates=None, *, cdm=False, on_progress=None):
    """Sinh dữ liệu sạch rồi chèn lỗi theo `rates` (mặc định ERROR_RATES).
    Trả về (files của 3 bệnh viện, ground_truth, clean, dòng trùng)."""
    rng = np.random.default_rng(seed)
    clean = make_clean(n, rng, cdm=cdm)
    if on_progress:
        on_progress(f"Đã sinh {len(clean):,} bản ghi gốc.")
    dirty, truth, dup = inject_errors(clean, rng, rates, cdm=cdm)
    if on_progress:
        on_progress(f"Đã chèn {len(truth):,} lỗi, gồm {len(dup):,} bản ghi trùng.")
    files = to_hospital_formats(dirty, dup, cdm=cdm)
    return files, truth, clean, dup


def write_dataset(files, truth, clean, out):
    """Ghi 5 file ra thư mục `out` (cùng định dạng mà src/loader/load_bronze.py đọc)."""
    os.makedirs(out, exist_ok=True)
    files["hospital_a"].to_csv(f"{out}/hospital_a.csv", index=False)
    files["hospital_b"].to_csv(f"{out}/hospital_b.csv", index=False)
    files["hospital_c"].to_json(f"{out}/hospital_c.jsonl", orient="records", lines=True)
    truth.to_csv(f"{out}/ground_truth.csv", index=False)
    clean.to_csv(f"{out}/clean_truth.csv", index=False)  # giá trị đúng, để đo correction accuracy


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=100_000, help="số bản ghi gốc (chưa tính bản trùng)")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="data/n100k")
    ap.add_argument("--cdm", action="store_true", help="sinh dữ liệu nguồn cho bốn bảng OMOP CDM")
    args = ap.parse_args()

    files, truth, clean, dup = build_dataset(args.n, args.seed, cdm=args.cdm)
    write_dataset(files, truth, clean, args.out)

    total = sum(len(v) for v in files.values())
    print(f"Tổng bản ghi xuất ra: {total} (gốc {args.n} + trùng {len(dup)})")
    print(truth.error_type.value_counts().to_string())
    print(f"Đã ghi vào: {args.out}")

if __name__ == "__main__":
    main()
