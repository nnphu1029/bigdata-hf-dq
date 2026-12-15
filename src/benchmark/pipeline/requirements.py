"""SRS pasted by the user on 2026-12-15. Never invent thresholds for 1M/10M."""
FR_IDS = [f"FR-{area}-{i:02d}" for area, count in
          (("ING", 5), ("DET", 5), ("COR", 6), ("GLD", 3), ("REG", 2), ("UI", 3))
          for i in range(1, count + 1)]
OTHER_IDS = [f"NFR-{area}-{i:02d}" for area, count in (("SAF", 5), ("OPS", 4)) for i in range(1, count + 1)]
AI_IDS = ["AI-DETECTION-PRECISION", "AI-DETECTION-RECALL", "AI-CORRECTION-ACCURACY", "AI-REGRESSION"]


def baseline_checks():
    checks = {key: {"status": "NOT_TESTED", "evidence": "Outside the evidence collected so far"}
            for key in FR_IDS + OTHER_IDS + AI_IDS}
    checks["AI-DETECTION-PRECISION"]["evidence"] = "SRS: overall >=95%, each error type >=85%. No injected-error oracle in this workload."
    checks["AI-DETECTION-RECALL"]["evidence"] = "SRS: >=92%. No injected-error oracle in this workload."
    checks["AI-CORRECTION-ACCURACY"]["evidence"] = "SRS: >=85% repaired records match original clean values. Remediation precision is not this metric; no clean-value oracle here."
    checks["AI-REGRESSION"]["evidence"] = "SRS: 0 clean records damaged. Requires before/after clean-truth scoring; not inferred from DQ counts."
    return checks


def assess_performance(n, metrics):
    specs = [
        ("SRS-2.3.1-BRONZE", "bronze_rows_per_s", 5000, ">="),
        ("SRS-2.3.1-SQL", "sql_rules_s", 30, "<"),
        # Conservative interpretation: include required feature preparation.
        ("SRS-2.3.1-ANOMALY", "anomaly_with_preparation_s", 60, "<"),
        ("SRS-2.3.1-TO-PROPOSALS", "machine_to_proposals_s", 300, "<"),
    ]
    rows = []
    for key, metric, target, operator in specs:
        value = metrics.get(metric)
        status = "NOT_MEASURED" if value is None else "REPORT_ONLY"
        if n == 100_000 and value is not None:
            passed = value >= target if operator == ">=" else value < target
            status = "PASS" if passed else "FAIL"
        rows.append({"id": key, "metric": metric, "value": value,
                     "target": f"{operator} {target}" if n == 100_000 else "Measure and report (SRS)", "status": status})
    return rows
