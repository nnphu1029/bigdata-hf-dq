"""Bounded rule comparison and receipt binding for grouped B4 rechecks."""

import argparse
import hashlib
import json

RULE_COUNT = 33
MAX_LOG_BYTES = 16 * 1024 * 1024
MARKER = "B42_COMPARISON_RECEIPT:"


class ComparisonError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise ComparisonError(message)


def rule_map(rows, mode):
    require(len(rows) == RULE_COUNT, "Invalid rule coverage")
    result = {}
    for row in rows:
        rule = row["rule_id"]
        count = row["issue_count"]
        require(isinstance(rule, str) and bool(rule)
                and rule not in result
                and type(count) is int and count >= 0, "Invalid rule coverage")
        result[rule] = ((row["category"], row["severity"], count)
                        if mode == "rollback" else count)
    return result


def compare_rows(before, after, mode, target):
    require(mode in ("execution", "rollback"), "Invalid comparison mode")
    old, new = rule_map(before, mode), rule_map(after, mode)
    require(set(old) == set(new), "Rule catalog mismatch")
    require(target in old, "Target rule missing")
    if mode == "rollback":
        require(old == new, "Restored rule results differ from parent")
        return {
            "rules_compared": RULE_COUNT,
            "total_rule_findings": sum(v[2] for v in new.values()),
            "target_rule": target,
            "target_findings": new[target][2],
        }
    require(old[target] > 0 and new[target] == 0, "Target rule not resolved")
    rules = [{
        "rule_id": rule, "before": old[rule], "after": new[rule],
        "reduction": old[rule] - new[rule],
    } for rule in sorted(old)]
    for row in rules:
        if row["reduction"] < 0:
            print(f"[REGRESSION] {row['rule_id']}: {row['before']} -> {row['after']}", flush=True)
    require(all(row["reduction"] >= 0 for row in rules), "New rule violations detected")
    return {"target_rule": target, "rules": rules, "regressed_rules": 0}


def log_key(artifact):
    path, version = artifact["path"], artifact["version"]
    require(isinstance(path, str) and path.startswith("s3a://silver/")
            and "`" not in path and ".." not in path.split("/")
            and type(version) is int and version >= 0, "Invalid Delta artifact")
    return path.removeprefix("s3a://silver/") + f"/_delta_log/{version:020d}.json"


def spark_log_sha(spark, artifact):
    path = spark._jvm.org.apache.hadoop.fs.Path("s3a://silver/" + log_key(artifact))
    fs = path.getFileSystem(spark.sparkContext._jsc.hadoopConfiguration())
    size = fs.getFileStatus(path).getLen()
    require(0 < size <= MAX_LOG_BYTES, "Invalid comparison Delta log size")
    stream = fs.open(path)
    try:
        payload = bytes(stream.readNBytes(int(size) + 1))
    finally:
        stream.close()
    require(len(payload) == size, "Comparison Delta log size changed")
    return hashlib.sha256(payload).hexdigest()


def collect_rules(spark, artifact, mode):
    columns = ["rule_id", "issue_count"]
    if mode == "rollback":
        columns += ["category", "severity"]
    return [
        row.asDict()
        for row in spark.read.format("delta")
        .option("versionAsOf", artifact["version"]).load(artifact["path"])
        .select(*columns).take(RULE_COUNT + 1)
    ]


def compute(spark, before, after, mode, target):
    return compare_rows(collect_rules(spark, before, mode),
                        collect_rules(spark, after, mode), mode, target)


def host_log_sha(s3, artifact):
    key = log_key(artifact)
    receipt = artifact["delta_log_receipt"]
    require(receipt["key"] == key, "Comparison Delta log path mismatch")
    response = s3.get_object(Bucket="silver", Key=key)
    stream = response["Body"]
    try:
        size = response["ContentLength"]
        require(0 < size <= MAX_LOG_BYTES
                and size == receipt["size_bytes"]
                and response["ETag"] == receipt["etag"]
                and response.get("VersionId") == receipt.get("version_id"),
                "Comparison Delta log receipt mismatch")
        payload = stream.read(MAX_LOG_BYTES + 1)
    finally:
        stream.close()
    require(len(payload) == size, "Comparison Delta log size changed")
    return hashlib.sha256(payload).hexdigest()


def identity(artifact, log_sha):
    return {"path": artifact["path"], "version": artifact["version"], "log_sha256": log_sha}


def bind_receipt(s3, result, before, after, mode, target):
    """Only invoked with a receipt captured from our successful Spark child."""
    require(result["mode"] == mode and result["body"]["target_rule"] == target,
            "Comparison receipt mode/target mismatch")
    require(before["rows"] == RULE_COUNT and after["rows"] == RULE_COUNT,
            "Invalid rule coverage")
    for label, artifact in (("before", before), ("after", after)):
        require(result[label] == identity(artifact, host_log_sha(s3, artifact)),
                "Comparison Delta artifact changed during recheck")
    body = result["body"]
    if mode == "rollback":
        require(body["rules_compared"] == RULE_COUNT and
                type(body["target_findings"]) is int and
                type(body["total_rule_findings"]) is int and
                0 <= body["target_findings"] <= body["total_rule_findings"],
                "Invalid rollback comparison")
        return {**body, "expected_artifact": before, "actual_artifact": after}
    rules = body["rules"]
    require(len(rules) == RULE_COUNT and len({r["rule_id"] for r in rules}) == RULE_COUNT
            and body["regressed_rules"] == 0
            and all(type(r["before"]) is int and type(r["after"]) is int
                    and r["before"] >= r["after"] >= 0
                    and r["reduction"] == r["before"] - r["after"] for r in rules),
            "Invalid rule comparison")
    selected = [r for r in rules if r["rule_id"] == target]
    require(len(selected) == 1 and selected[0]["before"] > 0 and selected[0]["after"] == 0,
            "Target rule not resolved")
    return {**body, "before_artifact": before, "after_artifact": after}


def main():
    from spark_session import create_spark_session, finish_spark_session
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()
    with open(args.plan, encoding="utf-8") as handle:
        plan = json.load(handle)
    before, after = plan["before"], plan["after"]
    mode, target = plan["mode"], plan["target_rule"]
    spark = create_spark_session("MedHarmoniQ-B4-RuleComparison", profile="dq")
    try:
        # Tie the compared rows to the immutable Delta logs at both ends of
        # the comparison; the host verifies these same bytes before registration.
        a, b = spark_log_sha(spark, before), spark_log_sha(spark, after)
        try:
            body = compute(spark, before, after, mode, target)
        except ComparisonError as exc:
            if mode != "execution":
                raise
            # Preserve the valid DQ publication even when correction fails
            # rule comparison. No receipt means no ledger registration.
            print("B42_COMPARISON_ERROR:", str(exc), flush=True)
            return
        require(a == spark_log_sha(spark, before) and b == spark_log_sha(spark, after),
                "Comparison Delta log changed")
        result = {"mode": mode, "before": identity(before, a),
                  "after": identity(after, b), "body": body}
        print(MARKER, json.dumps(result, sort_keys=True), flush=True)
        print("[PASS] Grouped correction rule comparison")
    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
