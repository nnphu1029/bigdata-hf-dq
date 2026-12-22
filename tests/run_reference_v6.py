"""Disposable-only archive checks including restoration and failed transactions."""

from uuid import uuid4
from unittest.mock import patch
from sqlalchemy import text
from hf_omop_demo import registry_batches as b, synthetic_reference as s
from scripts.check_gold_review import disposable
from generator.single_source import SCHEMA_PRESETS
from agent.correction import manual as m
from scripts.check_manual_review import check
from tempfile import TemporaryDirectory
from pathlib import Path
import os


def reject(fn):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError("Expected rejection")


def migration(reg):
    data, payload = s._build("vn_hospital", 1000, 42, True)
    name = "synth_vn_hospital_1000_seed42.csv"

    def old(raw):
        bid = b.submit(reg, "A", name, raw)
        with reg.begin() as c:
            c.execute(
                text(
                    "update registry.batch set state='review',bronze_rows=1010,run_id='legacy' where batch_id=:b"
                ),
                {"b": bid},
            )
        return bid

    valid = old(payload)
    wrong = old(payload + b" ")
    uploaded = old(payload)
    with reg.begin() as c:
        c.execute(
            text("update registry.batch set origin='legacy' where batch_id<>:b"),
            {"b": uploaded},
        )
    rows = {x["batch_id"]: x for x in b.list_batches(reg)}
    reject(lambda: s.restore(reg, rows[wrong]))
    reject(lambda: s.restore(reg, rows[uploaded]))
    s.restore(reg, rows[valid])
    reject(lambda: s.restore(reg, rows[valid]))
    with reg.connect() as c:
        assert (
            c.scalar(
                text("select count(*) from demo_reference.original where batch_id=:b"),
                {"b": valid},
            )
            == 1000
        )
        assert c.scalar(text("select count(*) from demo_reference.archive")) == 1
        assert c.scalar(text("select count(*) from registry.batch")) == 3
    with patch.object(s, "_archive", side_effect=ValueError("rollback test")):
        reject(lambda: s.generate(reg, "B", "vn_hospital", 100, 11, False))
    with reg.connect() as c:
        assert c.scalar(text("select count(*) from registry.batch")) == 3
    print("PASS legacy, wrong file, upload, replay, rollback")
    for preset in SCHEMA_PRESETS:
        n = 4101 if preset == "header_blind" else 123
        bid = s.generate(reg, "C", preset, n, 909, False)
        with reg.connect() as c:
            assert (
                c.scalar(
                    text(
                        "select count(*) from demo_reference.original where batch_id=:b"
                    ),
                    {"b": bid},
                )
                == n
            )
            assert (
                bytes(
                    c.scalar(
                        text("select file_bytes from registry.batch where batch_id=:b"),
                        {"b": bid},
                    )
                )
                == s._build(preset, n, 909, False)[1]
            )
    print("PASS all 5 presets without injection, chunking")


def verify(reg, db, batch, sample):
    clean = sample["clean"].set_index("record_id")
    n = 0
    with db.connect() as c:
        assert not c.exec_driver_sql(
            "SELECT to_regclass('demo_reference.original')"
        ).scalar()
        for kind in [m.UNIT, m.MISSING, m.RANGE]:
            for row in m.candidates(c, batch["run_id"], kind=kind):
                item = m.inspect_edit(c, batch, row["issue_id"])
                key = item["source"]["Mã dòng nguồn"]
                val, ref, why = s.lookup(reg, batch, item)
                if kind == m.UNIT:
                    assert val == SCHEMA_PRESETS[sample["preset"]]["creatinine_unit"]
                else:
                    assert (
                        float(val)
                        == clean.at[
                            key, "lvef" if item["label"] == "LVEF" else "nt_probnp"
                        ]
                    )
                reject(lambda: s.lookup(reg, dict(batch, batch_id=str(uuid4())), item))
                reject(
                    lambda: s.lookup(
                        reg,
                        batch,
                        dict(item, source={**item["source"], "Ngày": "1900-01-01"}),
                    )
                )
                n += 1
    print(sample["preset"], "validated", n)
    assert n == sum(int(len(clean) * x) for x in (0.02, 0.015, 0.01))


if __name__ == "__main__":
    with disposable("ref6_" + uuid4().hex) as reg:
        b.initialize(reg)
        migration(reg)
    for i, preset in enumerate(SCHEMA_PRESETS):
        with (
            TemporaryDirectory() as tmp,
            patch("hf_omop_demo.pipeline.ROOT", Path(tmp)),
            patch.dict(os.environ, {"LLM_BACKEND": "none"}),
            disposable("ref6_" + uuid4().hex) as reg,
        ):
            b.initialize(reg)
            size = 1000 if not i else 300
            seed = 42 if not i else 156 + i
            sample, raw = s._build(preset, size, seed, True)
            bid = s.generate(reg, "ABC"[i % 3], preset, size, seed, True)
            with disposable(b._database(bid)) as db:
                approve = b.approve_mapping

                def reviewed(engine, batch_id, spec, name):
                    return approve(
                        engine,
                        batch_id,
                        s.preset_mapping(spec, preset) if i >= 2 else spec,
                        name,
                    )

                with patch.object(b, "approve_mapping", side_effect=reviewed):
                    check(reg, db, bid, sample, verify)
