"""Reproduce appendix C and D table counts from the packaged evidence."""
import csv
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

root = Path(__file__).resolve().parent
data = root / "data" / "verification"


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


rules = read_rows(data / "catalog.csv")
assert len({row["rule_id"] for row in rules}) == len(rules) == 33
levels = defaultdict(Counter)
for row in rules:
    levels[row["rule_id"].split("_")[0]][row["severity"]] += 1
for domain, counts in levels.items():
    print(domain, counts, sum(counts.values()))

dqd = root.parent / "outputs/runs/docker_20261220/runs/report_validation/dqd.csv"
thresholds = defaultdict(list)
for row in read_rows(dqd):
    assert row["denominator"] == "1000" and row["dqd"] == row["project"] == row["injected"]
    thresholds[row["rule"], int(row["injected"])].append(row["default_exceeded"] == "True")
for key, exceeded in thresholds.items():
    assert len(exceeded) == 10
    print(key, sum(exceeded), "/", len(exceeded))

trials = read_rows(data / "correction.csv")
assert len(trials) == 18
groups = defaultdict(list)
for row in trials:
    assert row["quality_passed"] == "True" and row["correction_allow_llm_edits"] == "False"
    assert row["correct_operations"] == row["expected_operations"]
    assert row["manual_target_operations"] == row["clean_target_operations"] == "0"
    groups[int(row["n_rows"]), row["mode"]].append(row)
for key, rows in sorted(groups.items()):
    assert {r["seed"] for r in rows} == {"42", "43", "44"}
    complete = [r for r in rows if r["status"] == "OK"]
    times = [median(float(r[field]) for r in complete) for field in ("agent_s", "persistence_s")]
    print(key, len(complete), "/", len(rows), "median seconds", *times)
