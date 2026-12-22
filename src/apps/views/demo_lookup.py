"""Read-only lookup for the bundled synthetic fixture. No writes or DQ changes."""

import csv
import hashlib
import io
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text

from agent.correction import manual as m
from generator.single_source import build_single_source_dataset

FILE = "synth_eu_si_hospital_1000_seed42.csv"
CSV = Path(__file__).resolve().parents[3] / "demo_reference_eu_si_1000_seed42.csv"
KINDS = {m.MISSING: "missing", m.UNIT: "unit", m.RANGE: "range"}


@lru_cache(maxsize=1)
def fixture():
    df = build_single_source_dataset(n=1000, seed=42, preset="eu_si_hospital")["df"]
    return df.to_csv(index=False, lineterminator="\n").encode()


def matches(reg, batch):
    if batch["filename"] != FILE or batch["bronze_rows"] != 1010:
        return False
    with reg.connect() as c:
        return bool(
            c.scalar(
                text("""SELECT file_bytes=:payload FROM registry.batch
            WHERE batch_id=:b AND run_id=:r AND state='review'"""),
                dict(payload=fixture(), b=batch["batch_id"], r=batch["run_id"]),
            )
        )


def lookup(item):
    s = item["source"]
    if not m.source_available(s) or item["kind"] not in KINDS:
        raise ValueError("Không có nguồn duy nhất.")
    data = CSV.read_bytes().replace(b"\r\n", b"\n")
    if (
        hashlib.sha256(data).hexdigest()
        != "9e199af98a6a18839fb8a6541a632ced63604698824494a6ddb6e4db2eea8977"
    ):
        raise ValueError("Tệp đối chiếu khác bản đi kèm.")
    rows = [
        r
        for r in csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
        if r["Mã dòng"] == s["Mã dòng nguồn"] and r["Chỉ số"] == item["label"]
    ]
    if len(rows) != 1:
        raise ValueError("Không tìm thấy đúng một dòng đối chiếu.")
    row = rows[0]
    if not (
        row["Ngày"] == str(item["day"]) == s["Ngày"]
        and row["Loại"] == KINDS[item["kind"]]
        and item["unit"] == s["Đơn vị"]
        and s["Mã đo"] == item["mid"]
    ):
        raise ValueError("Ngày, phép đo, loại lỗi hoặc đơn vị không trùng khớp.")
    val = row["Nhập theo mẫu gốc"]
    unit = row["Đơn vị sau sửa"]
    old = row["Trước sửa"]
    if item["kind"] == m.UNIT:
        ok = (
            item["unit"] == old
            and val == unit
            and float(s["Giá trị gốc"]) == float(item["val"])
        )
        result = unit
    else:
        ok = unit == item["unit"]
        if item["kind"] == m.MISSING:
            ok = ok and item["val"] is None and not s["Giá trị gốc"] and old == "Thiếu"
        else:
            ok = ok and float(old) == float(item["val"]) == float(s["Giá trị gốc"])
        result = f"{val} {unit}"
    if not ok:
        raise ValueError("Dữ liệu hiện tại khác mẫu tiêm lỗi.")
    m.plan(item, val)
    reason = f"Đối chiếu CSV giả lập EU SI, seed 42, dòng {row['Mã dòng']} ngày {row['Ngày']}. {item['label']} trước tiêm lỗi là {result}."
    return val, row["Mã chứng từ thử"], reason


FIELDS = (
    "batch_id",
    "source_id",
    "date",
    "measurement",
    "old_value",
    "unit",
    "new_value",
    "reference",
    "reason",
)


def lookup_upload(data, item):
    """A reference is bound to a batch, source record, date and measurement."""
    if not data or len(data) > 2_000_000:
        raise ValueError("Cần tệp CSV từ 1 byte đến 2 MB.")
    if not m.source_available(item["source"]):
        raise ValueError("Thiếu dòng nguồn duy nhất.")
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")), strict=True)
    if tuple(reader.fieldnames or []) != FIELDS:
        raise ValueError("Tên hoặc thứ tự cột khác mẫu CSV.")
    src = item["source"]
    target = (src["Mã dòng nguồn"], str(item["day"]), item["label"])
    index = {}
    for row in reader:
        if None in row or any(not (x or "").strip() for x in row.values()):
            raise ValueError("CSV thiếu dữ liệu hoặc thừa cột.")
        if row["batch_id"] != item["batch_id"]:
            raise ValueError("Chứng từ thuộc lô khác.")
        key = (row["source_id"], row["date"], row["measurement"])
        if key in index:
            raise ValueError("Trùng mã dòng, ngày và chỉ số trong CSV.")
        index[key] = row
    if target not in index:
        raise ValueError("Chưa có chứng từ cho phép đo này. Chọn mục khác.")
    r = index[target]
    if not (
        src["Ngày"] == target[1]
        and src["Mã đo"] == item["mid"]
        and src["Đơn vị"] == item["unit"] == r["unit"]
    ):
        raise ValueError("Ngày, phép đo hoặc đơn vị chưa khớp.")
    old = r["old_value"]
    if item["val"] is None:
        ok = old == "MISSING" and not src["Giá trị gốc"]
    else:
        ok = float(old) == float(item["val"]) == float(src["Giá trị gốc"])
    if not ok:
        raise ValueError("Trị số hiện tại khác chứng từ.")
    val, ref, reason = (r[k].strip() for k in FIELDS[-3:])
    if (
        not 3 <= len(ref) <= 100
        or not 8 <= len(reason) <= 400
        or any(ord(ch) < 32 for ch in ref + reason)
    ):
        raise ValueError("Kiểm tra mã chứng từ (3–100 ký tự) và lý do (8–400 ký tự).")
    m.plan(item, val)
    return val, ref, reason + " · CSV " + hashlib.sha256(data).hexdigest()[:16]
