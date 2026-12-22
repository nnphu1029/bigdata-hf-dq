"""Regression checks using only synthetic, disposable registry and batch databases."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text

from agent.correction import apply_proposal
from agent.correction.executor import CorrectionError
from agent.correction import manual as m
from agent.harmonizer.models import MappingSpec
from generator.single_source import build_single_source_dataset
from hf_omop_demo import registry_batches as b
from hf_omop_demo.gold import assess
from scripts.check_gold_review import disposable


def check(reg, db, bid, sample, callback=None):
    b.process_next(reg)
    batch = b.list_batches(reg)[0]
    assert batch["state"] == "mapping", batch.get("error")
    b.approve_mapping(
        reg, bid, MappingSpec.model_validate_json(batch["mapping_json"]), "fixture"
    )
    b.process_next(reg)
    batch = b.list_batches(reg)[0]
    for _ in range(2):
        with db.connect() as c:
            groups = (
                c.execute(
                    text(
                        "SELECT group_id FROM analytics.cdm_proposal WHERE run_id=:r AND ops_json IS NOT NULL"
                    ),
                    {"r": batch["run_id"]},
                )
                .scalars()
                .all()
            )
            reserved = m._reserved(c, batch["run_id"])
            assert not any(
                x["mid"] in reserved for x in m.candidates(c, batch["run_id"])
            )
        for group in groups:
            assert apply_proposal(
                db, batch["run_id"], group, "fixture", "synthetic test"
            ).ok
        b.requeue(reg, bid, expected_run=batch["run_id"])
        b.process_next(reg)
        batch = b.list_batches(reg)[0]
    if callback:
        callback(reg, db, batch, sample)
        return
    run = batch["run_id"]
    clean = sample["clean"].set_index("record_id")

    def peek(kind):
        with db.connect() as c:
            return m.inspect_edit(
                c, batch, m.candidates(c, run, kind=kind)[0]["issue_id"]
            )

    def apply(item, new):
        return m.save(reg, batch, item, new, "qa", "fixture", "Synthetic source check")

    def rejected(f):
        try:
            f()
        except (ValueError, CorrectionError):
            return
        raise AssertionError("Invalid action accepted")

    item = peek(m.UNIT)
    rejected(lambda: apply(item, "invalid"))
    rejected(lambda: m.save(reg, batch, item, "umol/L", "", "ABC", "Synthetic source"))
    rejected(lambda: apply(dict(item, revision=(-1, 0)), "umol/L"))

    def vote(_):
        try:
            return apply(item, "umol/L")
        except (ValueError, CorrectionError):
            return None

    with ThreadPoolExecutor(2) as pool:
        ids = [i for i in pool.map(vote, range(2)) if i]
    assert len(ids) == 1
    with db.connect() as c:
        assert assess(c, 90) is None
        assert len(m.history(c)) == 1
    rejected(lambda: b.release(reg, bid, 0))
    m.undo(reg, batch, ids[0], "qa", "Revert fixture")
    rejected(lambda: m.undo(reg, batch, ids[0], "qa", "Repeat undo"))
    rejected(lambda: apply(item, "umol/L"))
    assert peek(m.UNIT)["unit"] == item["unit"]
    for kind in (m.UNIT, m.MISSING, m.RANGE):
        row = peek(kind)
        rid = row["source"]["Mã dòng nguồn"]
        value = (
            "umol/L"
            if kind == m.UNIT
            else str(clean.at[rid, "lvef" if row["label"] == "LVEF" else "nt_probnp"])
        )
        cid = apply(row, value)
        with db.connect() as c:
            assert (
                c.execute(
                    text(
                        "SELECT issue_id FROM analytics.cdm_correction_issue WHERE correction_id=:i"
                    ),
                    {"i": cid},
                ).scalar_one()
                == row["issue_id"]
            )
    b.requeue(reg, bid, expected_run=run)
    rejected(lambda: apply(item, "umol/L"))
    b.process_next(reg)
    new = b.list_batches(reg)[0]
    assert new["state"] == "review" and new["run_id"] != run
    with db.connect() as c:
        assert assess(c, 90) is not None
        assert len(m.history(c)) == 4
    m.undo(reg, new, cid, "qa", "Revert after check")
    with db.connect() as c:
        assert assess(c, 90) is None
    print("PASS: manual edits, conflict, audit, stale release, recheck and undo")


def main(callback=None, filename="test.csv"):
    if not __debug__:
        raise RuntimeError("Tests need assertions")
    sample = build_single_source_dataset(n=1000, seed=42, preset="eu_si_hospital")
    with (
        TemporaryDirectory() as tmp,
        patch("hf_omop_demo.pipeline.ROOT", Path(tmp)),
        patch.dict(os.environ, {"LLM_BACKEND": "none"}),
        disposable("hf_manual_test_" + uuid4().hex) as reg,
    ):
        b.initialize(reg)
        bid = b.submit(reg, "A", filename, sample["df"].to_csv(index=False).encode())
        with disposable(b._database(bid)) as db:
            check(reg, db, bid, sample, callback)


if __name__ == "__main__":
    main()
