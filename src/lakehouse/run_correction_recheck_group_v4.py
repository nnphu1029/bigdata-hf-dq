"""Append comparison to the current, optimized B3 dq-v4 Spark group."""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

from run_spark_group import dq_v4_jobs, execute


def stage_plan(bundle, directory):
    contract = bundle["contract"]
    comparison = bundle["comparison"]
    if comparison["mode"] not in ("execution", "rollback"):
        raise ValueError("Invalid correction comparison mode")
    path = Path(directory) / "dq.json"
    path.write_text(json.dumps(contract), encoding="utf-8")
    rule_plan = Path(directory) / "comparison.json"
    rule_plan.write_text(json.dumps({
        **comparison,
        "after": {"path": "s3a://silver/" + contract["output_prefix"] + "/rule_summary",
                  "version": 0},
    }), encoding="utf-8")
    return dq_v4_jobs(SimpleNamespace(plan=str(path), disabled_rules="")) + [
        ("b42_rule_comparison_v4.py", ["--plan", str(rule_plan)]),
    ]


def main():
    with open("/execution-plan.json", encoding="utf-8") as file:
        bundle = json.load(file)
    with tempfile.TemporaryDirectory(prefix="b42-group.") as tmp:
        # Retain the exact B3 contract and all eight original stages; use the
        # same mode so B3 feature-cache initialization is retained.
        execute("dq-v4", stage_plan(bundle, tmp))


if __name__ == "__main__":
    main()
