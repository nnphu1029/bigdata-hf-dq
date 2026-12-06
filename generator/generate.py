"""
Sinh dữ liệu suy tim giả lập cho 3 bệnh viện (3 quy ước khác nhau),
chèn lỗi có chủ đích và xuất nhãn thật (ground truth).

Chạy:  python generator/generate.py --n 100000 --seed 42 --out data/n100k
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


def make_clean(n, rng):
    hosp = rng.choice(["A", "B", "C"], size=n, p=[0.40, 0.35, 0.25])
    idx = np.arange(1, n + 1)
    age = rng.integers(40, 91, n)
    year = 2025 - age
    lvef = np.clip(rng.normal(38, 12, n), 10, 72).round(0)
    # NT-proBNP: lệch phải, cao hơn khi LVEF thấp
    base = np.exp(rng.normal(7.0, 1.0, n)) * (1 + (45 - lvef).clip(0) / 30)
    ntp = base.round(0)
    # NYHA tương quan với NT-proBNP
    q = pd.qcut(pd.Series(ntp).rank(method="first"), 4, labels=[1, 2, 3, 4]).astype(int).values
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
    return df


def inject_errors(clean, rng, rates=None):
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

    def pick(rate):
        free = np.where(~used)[0]
        k = min(int(n * rate), len(free))
        sel = rng.choice(free, k, replace=False)
        used[sel] = True
        return sel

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
    df.loc[s, "_unit_err"] = True; log(s, "unit", "creatinine")

    s = pick(rates.get("temporal", 0))
    h = len(s) // 2
    a = s[:h]  # xuất viện trước nhập viện
    df.loc[a, "discharge_date"] = df.loc[a, "admit_date"] - pd.to_timedelta(rng.integers(1, 10, len(a)), unit="D")
    log(a, "temporal", "discharge_date")
    b = s[h:]  # tử vong trước nhập viện
    df.loc[b, "death_date"] = df.loc[b, "admit_date"] - pd.to_timedelta(rng.integers(1, 100, len(b)), unit="D")
    log(b, "temporal", "death_date")

    s = pick(rates.get("coding", 0))
    df.loc[s, "icd10"] = rng.choice(INVALID_ICD, len(s)); log(s, "coding", "icd10")

    s = pick(rates.get("outlier", 0))  # NT-proBNP rất thấp nhưng NYHA IV, LVEF thấp
    df.loc[s, "nt_probnp"] = rng.integers(5, 40, len(s)).astype(float)
    df.loc[s, "nyha"] = 4
    df.loc[s, "lvef"] = rng.integers(10, 25, len(s)).astype(float)
    log(s, "outlier", "nt_probnp")

    # trùng lặp: sao chép dòng sạch sang record_id mới (cùng bệnh viện)
    k = int(n * rates.get("duplicate", 0))
    src = rng.choice(np.where(~used)[0], k, replace=False)
    dup = df.loc[src].copy()
    dup["record_id"] = [f"{h}-D{i:06d}" for h, i in zip(dup["hospital"], range(1, k + 1))]
    dup["_dup_of"] = df.loc[src, "record_id"].values
    truth.append(pd.DataFrame({"record_id": dup["record_id"].values,
                               "error_type": "duplicate", "field": "record"}))
    truth = pd.concat(truth, ignore_index=True)
    return df, truth, dup


def to_hospital_formats(df, dup):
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
    return out


def build_dataset(n, seed=42, rates=None):
    """Sinh dữ liệu sạch rồi chèn lỗi theo `rates` (mặc định ERROR_RATES).
    Trả về (files của 3 bệnh viện, ground_truth, clean, dòng trùng)."""
    rng = np.random.default_rng(seed)
    clean = make_clean(n, rng)
    dirty, truth, dup = inject_errors(clean, rng, rates)
    files = to_hospital_formats(dirty, dup)
    return files, truth, clean, dup


def write_dataset(files, truth, clean, out):
    """Ghi 5 file ra thư mục `out` (cùng định dạng mà loader/load_bronze.py đọc)."""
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
    args = ap.parse_args()

    files, truth, clean, dup = build_dataset(args.n, args.seed)
    write_dataset(files, truth, clean, args.out)

    total = sum(len(v) for v in files.values())
    print(f"Tổng bản ghi xuất ra: {total} (gốc {args.n} + trùng {len(dup)})")
    print(truth.error_type.value_counts().to_string())
    print(f"Đã ghi vào: {args.out}")

if __name__ == "__main__":
    main()
