"""Registry-side synthetic source archive. Never imported by detection or scoring."""

import csv
import hashlib
import io
import json
import math
import re
from uuid import uuid4

from sqlalchemy import text

from generator.single_source import (
    SCHEMA_PRESETS,
    build_single_source_dataset,
    CREAT_FACTOR,
)
from agent.harmonizer.catalog import MEASUREMENT_SLOT_META

META = {v["label"]: k for k, v in MEASUREMENT_SLOT_META.items()}


def install(c):
    if c.exec_driver_sql("SELECT to_regclass('demo_reference.original')").scalar():
        return
    c.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS demo_reference")
    c.exec_driver_sql(
        """ALTER TABLE registry.batch ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT 'legacy'"""
    )
    c.exec_driver_sql(
        "ALTER TABLE registry.batch ALTER COLUMN origin SET DEFAULT 'upload'"
    )
    c.exec_driver_sql("""CREATE TABLE demo_reference.archive (
      batch_id varchar(36) PRIMARY KEY REFERENCES registry.batch ON DELETE CASCADE,
      preset text NOT NULL, seed bigint NOT NULL, n integer NOT NULL, injected boolean NOT NULL,
      payload_sha256 text NOT NULL, slots jsonb NOT NULL, restored boolean NOT NULL,
      saved_at timestamptz NOT NULL DEFAULT now())""")
    c.exec_driver_sql("""CREATE TABLE demo_reference.original (
      batch_id varchar(36) REFERENCES demo_reference.archive ON DELETE CASCADE,
      source_id text NOT NULL, original jsonb NOT NULL, submitted jsonb NOT NULL,
      PRIMARY KEY(batch_id,source_id))""")


def _build(preset, n, seed, inject):
    if preset not in SCHEMA_PRESETS or not (100 <= n <= 200000 and 0 <= seed < 2**31):
        raise ValueError("Cấu hình giả lập ngoài phạm vi hỗ trợ.")
    data = build_single_source_dataset(
        n=n, seed=seed, rates=None if inject else {}, preset=preset
    )
    return data, data["df"].to_csv(index=False, lineterminator="\n").encode("utf-8")


def _archive(c, bid, data, payload, seed, inject, restored):
    df = data["clean"]
    slots = {
        v["semantic_slot"]: [k, v["unit"]]
        for k, v in data["ground_truth_mapping"].items()
    }
    c.execute(
        text("""INSERT INTO demo_reference.archive
       (batch_id,preset,seed,n,injected,payload_sha256,slots,restored)
       VALUES(:b,:p,:s,:n,:i,:h,CAST(:slots AS jsonb),:r)"""),
        dict(
            b=bid,
            p=data["preset"],
            s=seed,
            n=len(df),
            i=inject,
            h=hashlib.sha256(payload).hexdigest(),
            slots=json.dumps(slots),
            r=restored,
        ),
    )
    # Only original source IDs are indexed. A synthetic duplicate gets no invented original.
    incoming = data["df"].set_index(slots["source_record_id"][0], verify_integrity=True)
    with c.connection.driver_connection.cursor() as cur:
        for offset in range(0, len(df), 4096):
            part = df.iloc[offset : offset + 4096].copy()
            part["creatinine_rendered"] = (
                (part.creatinine * CREAT_FACTOR).round(1)
                if slots["meas_creatinine"][1] == "umol/L"
                else part.creatinine.round(2)
            )
            src = incoming.loc[part.record_id]
            buf = io.StringIO()
            writer = csv.writer(buf)
            for k, original, sent in zip(
                part.record_id,
                part.to_json(
                    orient="records", lines=True, date_format="iso", double_precision=15
                ).splitlines(),
                src.to_json(
                    orient="records", lines=True, double_precision=15
                ).splitlines(),
                strict=True,
            ):
                writer.writerow((bid, k, original, sent))
            buf.seek(0)
            cur.copy_expert(
                "COPY demo_reference.original(batch_id,source_id,original,submitted) FROM STDIN WITH (FORMAT CSV)",
                buf,
            )
    if c.scalar(
        text("SELECT count(*) FROM demo_reference.original WHERE batch_id=:b"),
        {"b": bid},
    ) != len(df):
        raise ValueError("Lưu thiếu dòng gốc. Hủy lô.")
    c.execute(
        text("UPDATE registry.batch SET origin='synthetic' WHERE batch_id=:b"),
        {"b": bid},
    )


def generate(reg, hospital, preset, n, seed, inject):
    from .registry_batches import HOSPITALS

    if hospital not in HOSPITALS:
        raise ValueError("Bệnh viện không hợp lệ.")
    data, payload = _build(preset, n, seed, inject)
    return submit_preview(reg, hospital, data, seed, inject, payload)


def submit_preview(reg, hospital, data, seed, inject, payload=None):
    """Archive the exact preview including custom injection rates, without regenerating."""
    from .registry_batches import HOSPITALS
    preset, n = data["preset"], len(data["clean"])
    if hospital not in HOSPITALS or preset not in SCHEMA_PRESETS or not 100 <= n <= 200000:
        raise ValueError("Cấu hình lô không hợp lệ.")
    if payload is None:
        payload = data["df"].to_csv(index=False, lineterminator="\n").encode("utf-8")
    bid = str(uuid4())
    with reg.begin() as c:
        c.execute(
            text("""INSERT INTO registry.batch(batch_id,hospital,filename,file_bytes,state)
            VALUES(:b,:h,:f,:data,'queued')"""),
            dict(
                b=bid, h=hospital, f=f"synth_{preset}_{n}_seed{seed}.csv", data=payload
            ),
        )
        _archive(c, bid, data, payload, seed, inject, False)
    return bid


def legacy(batch):
    match = re.fullmatch(
        r"synth_([a-z_]+)_([0-9]{1,6})_seed([0-9]{1,10})\.csv", batch["filename"]
    )
    if batch.get("origin") == "legacy" and match and match[1] in SCHEMA_PRESETS:
        return match[1], int(match[2]), int(match[3])


def restore(reg, batch):
    params = legacy(batch)
    if not params:
        raise ValueError("Không có cấu hình lô giả lập cũ.")
    preset, n, seed = params
    with reg.begin() as c:
        persisted = c.execute(
            text("""SELECT file_bytes,filename FROM registry.batch
         WHERE batch_id=:b AND origin='legacy' AND state='review' AND run_id=:r FOR UPDATE"""),
            {"b": batch["batch_id"], "r": batch["run_id"]},
        ).first()
        if not persisted or persisted.filename != batch["filename"]:
            raise ValueError("Lô đã thay đổi hoặc không thuộc phiên bản cũ.")
        raw = bytes(persisted.file_bytes)
        for inject in (True, False):
            data, payload = _build(preset, n, seed, inject)
            if raw == payload:
                _archive(c, batch["batch_id"], data, raw, seed, inject, True)
                return
        raise ValueError(
            "Nội dung lô khác bộ sinh hiện tại. Không lưu bản tham chiếu suy đoán."
        )


def originals(reg, batch, keys):
    if batch.get("origin") != "synthetic" or not keys:
        return {}
    with reg.connect() as c:
        return {
            x["source_id"]: x
            for x in c.execute(
                text("""
          SELECT o.source_id,o.original,o.submitted,a.slots,a.preset,a.seed,a.payload_sha256,a.restored
          FROM demo_reference.original o JOIN demo_reference.archive a USING(batch_id)
          JOIN registry.batch b USING(batch_id)
          WHERE b.batch_id=:b AND b.run_id=:r AND b.state='review' AND b.origin='synthetic'
          AND o.source_id=ANY(:keys)"""),
                dict(b=batch["batch_id"], r=batch["run_id"], keys=list(keys)),
            ).mappings()
        }


def compare(line, record):
    if not record:
        raise ValueError("Không có bản gốc duy nhất cho dòng này.")
    slots = record["slots"]
    slot = META.get(line["Chỉ số"])
    clean = record["original"]
    if (
        not slot
        or slot not in slots
        or line["Mã dòng nguồn"] != clean["record_id"]
        or line["Ngày"] != clean["admit_date"][:10]
    ):
        raise ValueError("Mã dòng, ngày hoặc chỉ số không khớp bản gốc.")
    col, unit = slots[slot]
    if line["Cột gốc"] != col:
        raise ValueError("Cột nguồn không đúng ánh xạ của bộ sinh.")
    raw = record["submitted"]
    incoming = raw[col]
    old_unit = (
        raw[slots["meas_creatinine_unit_col"][0]] if slot == "meas_creatinine" else ""
    ) or unit
    val = clean["creatinine_rendered" if slot == "meas_creatinine" else slot[5:]]
    if val is None or not math.isfinite(val) or line["Đơn vị"] != old_unit:
        raise ValueError("Đơn vị hoặc trị số không khớp cấu hình.")
    if (incoming is None and line["Giá trị gốc"]) or (
        incoming is not None and float(line["Giá trị gốc"]) != incoming
    ):
        raise ValueError("Giá trị Bronze khác bản lưu khi sinh lô.")
    return val, unit, incoming, old_unit


class AlreadyMatched(ValueError):
    """A confirmed match never belongs in the repair queue."""


def lookup(reg, batch, item, *, records=None):
    from agent.correction import manual as m

    line = item["source"]
    if (
        not m.source_available(line)
        or item["batch_id"] != batch["batch_id"]
        or item["run_id"] != batch["run_id"]
        or item["mid"] != line["Mã đo"]
        or item["label"] != line["Chỉ số"]
        or str(item["day"]) != line["Ngày"]
    ):
        raise ValueError("Không xác định được đúng phép đo.")
    key = line["Mã dòng nguồn"]
    rec = (originals(reg, batch, [key]) if records is None else records).get(key)
    val, unit, incoming, old_unit = compare(line, rec)
    current = None if item["val"] is None else float(item["val"])
    if current == val and item["unit"] == unit:
        raise AlreadyMatched("Phép đo đã khớp bản gốc.")
    if old_unit != item["unit"] or current != incoming:
        raise ValueError("OMOP đã thay đổi. Cần đối chiếu lại.")
    if item["kind"] == m.UNIT:
        if val != incoming:
            raise ValueError("Cần kiểm tra cả đơn vị và trị số.")
        new = unit
    else:
        if unit != old_unit:
            raise ValueError("Cần kiểm tra nhãn đơn vị trước.")
        new = str(val)
    m.plan(item, new)
    return (
        new,
        f"DB-{batch['batch_id']}-{key}",
        f"Đối chiếu bản gốc giả lập {rec['preset']} seed {rec['seed']} ngày {line['Ngày']}. {item['label']} = {val} {unit}. Nguồn {rec['payload_sha256'][:12]}.",
    )


def preset_mapping(spec, preset):
    """Optional human-reviewed schema template. No query for clean data."""
    from agent.harmonizer.catalog import SLOT_BY_NAME

    cfg = SCHEMA_PRESETS[preset]
    slots = {name: slot for slot, name in cfg["columns"].items()}
    units = {
        "meas_lvef": "%",
        "meas_bnp": "pg/mL",
        "meas_systolic_bp": "mmHg",
        "meas_diastolic_bp": "mmHg",
        "meas_creatinine": cfg["creatinine_unit"],
        "meas_nt_probnp": cfg["ntprobnp_unit"],
        "meas_heart_rate": cfg["heart_rate_unit"],
        "meas_potassium": cfg["potassium_unit"],
    }
    if not set(slots).issubset({x.source_column for x in spec.mappings}):
        raise ValueError("Tên cột không khớp khuôn dữ liệu.")
    result = []
    for m in spec.mappings:
        key = slots.get(m.source_column, "unmapped_ignore")
        slot = SLOT_BY_NAME[key]
        result.append(
            m.model_copy(
                update=dict(
                    semantic_slot=key,
                    target_table=slot.target_table,
                    unit=units.get(key),
                    date_format=cfg["date_format"] if slot.is_date else None,
                    gender_map=cfg["gender_map"] if key == "gender" else None,
                    decided_by="human",
                    needs_review=True,
                    conflict=False,
                    explanation="Khuôn nguồn giả lập do người duyệt chọn",
                )
            )
        )
    return spec.model_copy(update={"mappings": result})


def repair_page(reg, conn, batch, kind, person, page, auto):
    """Resolve sources in chunks. Page only after removing confirmed matches."""
    from agent.correction import manual
    from hf_omop_demo.source_review import measurement_context

    units = {}
    for label, unit in conn.exec_driver_sql("""
        SELECT DISTINCT measurement_source_value, source_unit
        FROM dq_config.measurement_unit_map WHERE is_active AND source_unit IS NOT NULL
    """):
        units.setdefault(label, []).append(unit)
    run = batch["run_id"]
    start, chunk, block = (page - 1) * 50, 500, 1
    visible, matched, uncertain = [], 0, 0
    while True:
        rows = manual.candidates(
            conn, run, kind=kind, person=person, page=block, size=chunk
        )
        if not rows:
            break
        group = rows[:chunk]
        lines = measurement_context(
            conn, list({r["person_id"] for r in group}), batch["mapping_json"]
        )
        keys = {
            lines[r["mid"]]["Mã dòng nguồn"]
            for r in group
            if manual.source_available(lines.get(r["mid"]))
        }
        records = originals(reg, batch, keys)
        for row in group:
            item = dict(
                row,
                source=lines.get(row["mid"]),
                batch_id=batch["batch_id"],
                units=units.get(row["label"], []),
            )
            try:
                lookup(reg, batch, item, records=records)
            except AlreadyMatched:
                matched += 1
                continue
            except (ValueError, TypeError, KeyError):
                uncertain += 1
                if auto:
                    continue
            visible.append(row)
        if len(rows) <= chunk or len(visible) > start + 50:
            break
        block += 1
    return visible[start : start + 51], matched, uncertain
