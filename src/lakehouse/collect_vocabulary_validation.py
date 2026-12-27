"""Collect and reconcile vocabulary validation results."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path


MAX_LOG_BYTES = 32 * 1024 * 1024

EXPECTED_TABLES = {
    "DOMAIN",
    "VOCABULARY",
    "CONCEPT_CLASS",
    "RELATIONSHIP",
    "CONCEPT",
    "CONCEPT_RELATIONSHIP",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical_bytes(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def digest(value):
    return hashlib.sha256(
        canonical_bytes(value)
    ).hexdigest()


def read_summary(path, marker):
    path = Path(path)

    require(
        path.stat().st_size <= MAX_LOG_BYTES,
        f"Log too large: {path}",
    )

    payload = path.read_bytes()
    text = payload.decode("utf-8")

    require(
        text.count(marker) == 1,
        f"Missing or ambiguous summary: {path}",
    )

    tail = text.split(marker, 1)[1].lstrip()

    summary, _ = json.JSONDecoder().raw_decode(tail)

    require(
        isinstance(summary, dict),
        f"Invalid summary: {path}",
    )

    return summary, hashlib.sha256(payload).hexdigest()


def verify_identity(report, version, attempt):
    require(
        report.get("version_id") == version,
        "Version mismatch",
    )

    require(
        report.get("attempt_id") == attempt,
        "Attempt mismatch",
    )

    require(
        report.get("publication_ready") is False,
        "Unexpected publication state",
    )


def verify_structure(report):
    require(
        report["status"]
        == "VOCABULARY_STRUCTURE_VERIFIED",
        "Structural validation not passed",
    )

    require(
        report["failed_tables"] == [],
        "Structural validation has failures",
    )

    tables = report["tables"]

    if isinstance(tables, dict):
        tables = list(tables.values())

    require(
        len(tables) == 6
        and {t["table"] for t in tables}
        == EXPECTED_TABLES,
        "Invalid structural table set",
    )

    total = 0

    for table in tables:
        rows = table["actual_rows"]

        require(
            type(rows) is int and rows > 0,
            "Invalid table row count",
        )

        require(
            table["status"] == "PASS"
            and table["distinct_keys"] == rows
            and table["null_keys"] == 0
            and table["duplicate_key_rows"] == 0,
            f"Invalid structure: {table['table']}",
        )

        total += rows

    require(
        total == report["total_rows"],
        "Structural row count mismatch",
    )

    return total


def verify_references(report):
    require(
        report["status"]
        == "VOCABULARY_REFERENCES_VERIFIED",
        "Referential validation not passed",
    )

    require(
        report["checks_executed"] == 11
        and report["checks_passed"] == 11
        and report["checks_requiring_review"] == [],
        "Invalid reference summary",
    )

    references = report["references"]

    require(
        len(references) == 11
        and {r["check_id"] for r in references}
        == {f"FK{i:02d}" for i in range(1, 12)},
        "Invalid reference check set",
    )

    for ref in references:
        require(
            ref["status"] == "PASS"
            and ref["missing_rows"] == 0
            and ref["missing_distinct_keys"] == 0
            and ref["null_references"] == 0
            and ref["matched_rows"] == ref["source_rows"],
            f"Invalid reference: {ref['check_id']}",
        )


def verify_semantics(report, as_of):
    require(
        report["status"]
        == "VOCABULARY_SEMANTICS_VERIFIED",
        "Semantic validation not passed",
    )

    require(
        report["as_of_date"] == as_of,
        "Semantic reference date mismatch",
    )

    require(
        report["checks_executed"] == 9
        and report["checks_passed"] == 7
        and report["checks_profiled"] == 2
        and report["checks_requiring_review"] == [],
        "Invalid semantic summary",
    )

    results = report["results"]

    require(
        len(results) == 9
        and {r["check_id"] for r in results}
        == {f"SV{i:02d}" for i in range(1, 10)},
        "Invalid semantic check set",
    )

    checks = {
        item["check_id"]: item
        for item in results
    }

    for i in range(1, 6):
        item = checks[f"SV{i:02d}"]

        require(
            item["status"] == "PASS"
            and item["violations"] == 0,
            f"Invalid semantic check: SV{i:02d}",
        )

    require(
        checks["SV06"]["status"] == "PROFILED"
        and checks["SV09"]["status"] == "PROFILED",
        "Invalid profiling status",
    )

    require(
        checks["SV07"]["status"] == "PASS"
        and checks["SV07"]["missing_vocabularies"] == [],
        "Missing required vocabularies",
    )

    maps = checks["SV08"]

    require(
        maps["status"] == "PASS"
        and maps["active_maps"] > 0
        and maps["non_active_standard_targets"] == 0
        and maps["eligible_maps"] == maps["active_maps"],
        "Invalid Maps to targets",
    )

    cardinality = checks["SV09"]

    require(
        cardinality["mapped_sources"]
        == cardinality["single_target_sources"]
        + cardinality["multiple_target_sources"],
        "Mapping cardinality mismatch",
    )

    require(
        0 < cardinality["mapped_sources"]
        <= maps["eligible_maps"],
        "Invalid mapped source count",
    )

    return maps, cardinality


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--version", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", required=True)

    parser.add_argument(
        "--structure-log",
        default="/tmp/vocabulary-integrity-v2.log",
    )

    parser.add_argument(
        "--references-log",
        default="/tmp/vocabulary-references.log",
    )

    parser.add_argument(
        "--semantics-log",
        default="/tmp/vocabulary-semantics.log",
    )

    args = parser.parse_args()

    require(
        re.fullmatch(r"[0-9a-f]{64}", args.version),
        "Invalid version",
    )

    require(
        re.fullmatch(r"[0-9a-f]{32}", args.attempt),
        "Invalid attempt",
    )

    sources = {
        "structure": (
            args.structure_log,
            "===== STRUCTURAL INTEGRITY SUMMARY =====",
        ),
        "references": (
            args.references_log,
            "===== REFERENTIAL INTEGRITY SUMMARY =====",
        ),
        "semantics": (
            args.semantics_log,
            "===== SEMANTIC VALIDATION SUMMARY =====",
        ),
    }

    reports = {}
    log_hashes = {}

    for name, (path, marker) in sources.items():
        report, log_hash = read_summary(path, marker)

        verify_identity(
            report,
            args.version,
            args.attempt,
        )

        reports[name] = report
        log_hashes[name] = log_hash

    total_rows = verify_structure(
        reports["structure"]
    )

    verify_references(
        reports["references"]
    )

    maps, cardinality = verify_semantics(
        reports["semantics"],
        args.as_of,
    )

    output = {
        "schema_version": 1,
        "status": "VALIDATION_EVIDENCE_COLLECTED",
        "version_id": args.version,
        "attempt_id": args.attempt,
        "as_of_date": args.as_of,
        "snapshot_version": 0,
        "evidence_source": "LOCAL_EXECUTION_LOGS",
        "log_sha256": log_hashes,
        "summary": {
            "total_rows": total_rows,
            "tables_passed": 6,
            "references_passed": 11,
            "semantic_checks_passed": 7,
            "semantic_checks_profiled": 2,
            "eligible_maps": maps["eligible_maps"],
            "mapped_sources": cardinality[
                "mapped_sources"
            ],
            "multiple_target_sources": cardinality[
                "multiple_target_sources"
            ],
        },
        "reports": reports,
        "publication_ready": False,
    }

    output["report_sha256"] = digest(output)

    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("xb") as stream:
        stream.write(canonical_bytes(output))

    print(json.dumps({
        "status": output["status"],
        "output": str(path),
        "report_sha256": output["report_sha256"],
        "summary": output["summary"],
        "publication_ready": False,
    }, indent=2))

    print("[PASS] Validation evidence collected")


if __name__ == "__main__":
    main()
