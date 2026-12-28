"""Immutable publication of validated Data Quality runs."""

import argparse
import json

from lakehouse.bronze_reader import get_s3_client
from lakehouse.dq_reader import DQReader
from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)
from lakehouse.validation_contract_v4 import (
    canonical_bytes,
    digest,
    MAX_BYTES,
)

BUCKET = "silver"

ARTIFACTS = {
    "rule_issues": "rule_issues",
    "rule_summary": "rule_summary",
    "iqr_issues": "iqr_issues",
    "iqr_summary": "iqr_summary",
    "psi_issues": "psi_issues",
    "psi_summary": "psi_summary",
    "psi_bins": "psi_bins",
    "if_issues": "if_issues",
    "if_scores": "if_scores",
    "if_summary": "if_summary",
    "measurement_analysis":
        "features/measurement_analysis",
    "patient_year":
        "features/patient_year",
    "issues_detail":
        "consolidated/issues_detail",
    "issue_groups":
        "consolidated/issue_groups",
    "dq_summary":
        "metrics/dq_summary",
    "table_metrics":
        "metrics/table_metrics",
}

MODELS = {
    "if_preprocessing": "models/if_preprocessing",
    "isolation_forest": "models/isolation_forest",
}

IDENTITY = (
    "source",
    "batch_id",
    "approval_id",
    "attempt_id",
    "dq_run_id",
    "publication_sha256",
    "output_prefix",
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def list_objects(s3, prefix):
    paginator = s3.get_paginator("list_objects_v2")

    for page in paginator.paginate(
        Bucket=BUCKET,
        Prefix=prefix,
    ):
        yield from page.get("Contents", [])


def object_receipt(s3, key):
    response = s3.head_object(
        Bucket=BUCKET,
        Key=key,
    )

    require(
        response["ContentLength"] > 0,
        f"Empty artifact: {key}",
    )

    return {
        "key": key,
        "etag": response["ETag"],
        "size_bytes": response["ContentLength"],
        "version_id": response.get("VersionId"),
    }


def read_validation(s3, contract):
    prefix = (
        contract["output_prefix"]
        + "/publication_validation/"
    )

    objects = list(
        list_objects(s3, prefix)
    )

    keys = [
        item["Key"]
        for item in objects
        if item["Key"].rsplit("/", 1)[-1]
        .startswith("part-")
    ]

    require(
        len(keys) == 1,
        "Expected exactly one validation report",
    )

    require(
        any(
            item["Key"] == prefix + "_SUCCESS"
            for item in objects
        ),
        "Validation output incomplete",
    )

    response = s3.get_object(
        Bucket=BUCKET,
        Key=keys[0],
    )

    body = response["Body"]

    try:
        payload = body.read(MAX_BYTES + 1)
    finally:
        body.close()

    require(
        0 < len(payload) <= MAX_BYTES,
        "Invalid validation report size",
    )

    report = json.loads(payload)

    require(
        report["schema_version"] == 1,
        "Unsupported validation version",
    )

    require(
        report["status"] == "VALIDATED",
        "DQ validation not accepted",
    )

    for field in IDENTITY:
        require(
            report[field] == contract[field],
            f"Validation identity mismatch: {field}",
        )

    require(
        set(report["artifacts"]) == set(ARTIFACTS),
        "Invalid Delta artifact set",
    )

    require(
        set(report["models"]) == set(MODELS),
        "Invalid ML model set",
    )

    expected_checks = {
        f"{name}: lineage"
        for name in ARTIFACTS
    } | {
        "Rule summary consistency",
        "IQR summary consistency",
        "PSI summary consistency",
        "Isolation Forest summary row",
        "Isolation Forest score coverage",
        "Isolation Forest anomaly count",
        "Measurement feature coverage",
        "Consolidation count",
        "Group count consistency",
        "Detector count consistency",
        "Unique issue IDs",
        "Unique group IDs",
        "DQ summary row",
        "DQ summary counts",
        "Silver input counts",
        "Patient count consistency",
        "DQ score consistency",
        "Table metric counts",
        "Quarantine and partial lineage",
        "if_preprocessing: model metadata",
        "isolation_forest: model metadata",
    }

    require(
        len(report["checks"]) == len(expected_checks)
        and set(report["checks"]) == expected_checks,
        "Validation checks incomplete",
    )

    return report, keys[0]


def build_manifest(s3, contract):
    report, report_key = read_validation(
        s3, contract
    )

    prefix = contract["output_prefix"]
    root = "s3a://silver/" + prefix

    artifacts = {}

    for name, relative_path in ARTIFACTS.items():
        receipt = report["artifacts"][name]

        require(
            receipt["path"] == f"{root}/{relative_path}"
            and type(receipt["version"]) is int
            and receipt["version"] == 0
            and receipt["format"] == "delta"
            and type(receipt["rows"]) is int
            and receipt["rows"] >= 0,
            f"Invalid Delta receipt: {name}",
        )

        log_key = (
            f"{prefix}/{relative_path}/"
            "_delta_log/00000000000000000000.json"
        )

        artifacts[name] = {
            **receipt,
            "delta_log_receipt":
                object_receipt(s3, log_key),
        }

    models = {}

    for name, relative_path in MODELS.items():
        receipt = report["models"][name]

        require(
            receipt["path"] == f"{root}/{relative_path}"
            and receipt["format"] == "spark_ml",
            f"Invalid model receipt: {name}",
        )

        files = []

        for item in list_objects(
            s3,
            f"{prefix}/{relative_path}/",
        ):
            if item["Size"] > 0:
                files.append({
                    "key": item["Key"],
                    "etag": item["ETag"],
                    "size_bytes": item["Size"],
                })

        require(
            any(
                "/metadata/" in f["key"]
                for f in files
            ),
            f"Missing model metadata: {name}",
        )

        files.sort(key=lambda f: f["key"])

        models[name] = {
            **receipt,
            "file_count": len(files),
            "inventory_sha256": digest(files),
        }

    summary = report["summary"]

    total = sum(
        artifacts[name]["rows"]
        for name in (
            "rule_issues",
            "iqr_issues",
            "psi_issues",
            "if_issues",
        )
    )

    require(
        total
        == summary["total_issues"]
        == artifacts["issues_detail"]["rows"],
        "Manifest issue count mismatch",
    )

    require(
        summary["issue_groups"]
        == artifacts["issue_groups"]["rows"],
        "Manifest group count mismatch",
    )

    require(
        summary["total_people"]
        == contract["tables"]["person"]
        and summary["total_records"]
        == sum(contract["tables"].values()),
        "Manifest Silver counts mismatch",
    )

    require(
        summary["partial"] == contract["partial"]
        and summary["record_quarantine_count"]
        == contract["record_quarantine_count"],
        "Manifest quarantine mismatch",
    )

    return {
        "schema_version": 1,
        "status": "PUBLISHED",
        **{
            field: contract[field]
            for field in IDENTITY
        },
        "partial": contract["partial"],
        "record_quarantine_count":
            contract["record_quarantine_count"],
        "input_counts": contract["tables"],
        "validation_report_key": report_key,
        "validation_report_sha256": digest(report),
        "validation_checks": len(report["checks"]),
        "artifacts": artifacts,
        "models": models,
        "detector_counts": report["detector_counts"],
        "summary": summary,
    }


def get_contract(s3, **identity):
    return DQReader(
        s3=s3,
        **identity,
    ).contract


def publish(s3, **identity):
    contract = get_contract(s3, **identity)

    manifest = build_manifest(s3, contract)

    key = (
        contract["output_prefix"]
        + "/manifest.json"
    )

    write_once(s3, key, manifest)

    return {
        "manifest_key": key,
        "manifest_sha256": digest(manifest),
        "manifest": manifest,
    }


def read_published(s3, **identity):
    contract = get_contract(s3, **identity)

    key = (
        contract["output_prefix"]
        + "/manifest.json"
    )

    manifest = read_json(s3, key)

    require(
        manifest["status"] == "PUBLISHED",
        "DQ run not published",
    )

    expected = build_manifest(s3, contract)

    require(
        canonical_bytes(manifest)
        == canonical_bytes(expected),
        "Published DQ identity changed",
    )

    return manifest


def main():
    parser = argparse.ArgumentParser()

    for field in (
        "source",
        "batch-id",
        "approval-id",
        "attempt-id",
        "dq-run-id",
    ):
        parser.add_argument(
            "--" + field,
            required=True,
        )

    parser.add_argument(
        "--allow-partial",
        action="store_true",
    )

    parser.add_argument(
        "--read-only",
        action="store_true",
    )

    args = vars(parser.parse_args())

    read_only = args.pop("read_only")

    s3 = get_s3_client()

    try:
        if read_only:
            manifest = read_published(s3, **args)

            print("DQ PUBLICATION READ: SUCCESS")
            print("MANIFEST SHA256:", digest(manifest))

        else:
            result = publish(s3, **args)
            manifest = result["manifest"]

            print("MANIFEST KEY:", result["manifest_key"])
            print("MANIFEST SHA256:",
                  result["manifest_sha256"])
            print("DQ PUBLICATION: SUCCESS")

        print("STATUS:", manifest["status"])
        print("DELTA ARTIFACTS:", len(manifest["artifacts"]))
        print("ML MODELS:", len(manifest["models"]))
        print("VALIDATION CHECKS:",
              manifest["validation_checks"])
        print("TOTAL ISSUES:",
              manifest["summary"]["total_issues"])
        print("DQ SCORE:",
              manifest["summary"]["dq_score_pct"])

    finally:
        s3.close()


if __name__ == "__main__":
    main()
