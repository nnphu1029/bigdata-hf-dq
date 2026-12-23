"""Synthetic test only. Reference values never feed the application outside this test."""

from agent.correction import manual as m
from hf_omop_demo import registry_batches as b
from hf_omop_demo.source_review import assess, browse, compare, other_blockers
from scripts.check_manual_review import main


def run(reg, db, batch, sample):
    clean = sample["clean"].set_index("record_id")
    with db.connect() as c:
        print("Before", assess(c, 90))
    count = 0
    for kind in [m.UNIT, m.MISSING, m.RANGE]:
        with db.connect() as c:
            targets = m.candidates(c, batch["run_id"], kind=kind)
        for row in targets:
            with db.connect() as c:
                item = m.inspect_edit(c, batch, row["issue_id"])
            key = item["source"]["Mã dòng nguồn"]
            val = (
                "umol/L"
                if kind == m.UNIT
                else str(
                    clean.at[key, "lvef" if row["label"] == "LVEF" else "nt_probnp"]
                )
            )
            m.save(
                reg,
                batch,
                item,
                val,
                "Fixture",
                key,
                "Synthetic reference from test generator",
            )
            count += 1
    assert count == 45
    b.requeue(reg, batch["batch_id"], expected_run=batch["run_id"])
    b.process_next(reg)
    fresh = b.list_batches(reg)[0]
    run = fresh["run_id"]
    with db.connect() as c:
        print("After", assess(c, 90), "other", other_blockers(c, run))
        assert other_blockers(c, run) == 0
        assert len(m.history(c)) == 45
        docs = 0
        for rule, n, _ in browse(c, run):
            for page in range(1, (n + 49) // 50 + 1):
                rows = browse(c, run, rule=rule, page=page)
                comp = compare(c, rows, batch["mapping_json"])
                for r in comp.values():
                    docs += sum("Chứng từ" in x for x in r["lines"])
                    if not r["ok"]:
                        print(
                            "mismatch",
                            rule,
                            [x for x in r["lines"] if x["Đối chiếu"] != "Khớp"][:1],
                        )
                    assert r["ok"]
        print(
            "PASS: 45 synthetic edits. Referenced measurements in statistical checks:",
            docs,
        )


if __name__ == "__main__":
    main(run)
