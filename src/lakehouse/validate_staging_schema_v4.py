"""Read-only Delta snapshot and OMOP schema validation."""

import argparse
import json

from validate_staging_integrity_v4 import (
    validate_integrity,
    validate_lineage,
    validate_quarantine,
    validate_concepts,
)


from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from validation_contract_v4 import (
    compare_schema,
    expected_schema,
    load_contract,
    validate_contract,
)


def open_snapshots(spark, contract):

    validate_contract(contract)

    base = contract["staging_path"]
    version = contract["snapshot_version"]

    frames = {}

    for name in contract["artifacts"]:

        path = f"{base}/{name}"

        frame = (
            spark.read.format("delta")
            .option("versionAsOf", version)
            .load(path)
        )

        # Force schema resolution without collecting rows.
        _ = frame.schema

        frames[name] = frame

        print(
            f"[PASS] Delta snapshot: {name} "
            f"(version={version})",
            flush=True,
        )

    return frames


def validate_schema(frames, contract):

    results = {}
    failed = []

    for table in sorted(contract["tables"]):

        fields = [
            (
                field.name,
                field.dataType.simpleString(),
            )
            for field in frames[table].schema.fields
        ]

        expected = expected_schema(table)

        issues = compare_schema(
            fields,
            expected,
        )

        passed = not any(issues.values())

        results[table] = {
            "status": "PASS" if passed else "FAIL",
            "expected_columns": len(expected),
            "actual_columns": len(fields),
            **issues,
        }

        if not passed:
            failed.append(table)

        print(
            f"[{'PASS' if passed else 'FAIL'}] "
            f"OMOP schema: {table} "
            f"({len(fields)}/{len(expected)} columns)",
            flush=True,
        )

    if failed:

        print(
            json.dumps(
                results,
                indent=2,
                ensure_ascii=False,
            ),
            flush=True,
        )

        raise RuntimeError(
            "OMOP schema validation failed: "
            + ", ".join(failed)
        )

    return results


def validation_shuffle_partitions(contract, cores):
    rows = max(
        *contract["tables"].values(),
        contract["record_quarantine_count"],
        contract["details"]["person"]["accepted_observations"],
    )
    return max(8, cores, (rows + 99999) // 100000)


def execute(spark, contract):

    validate_contract(contract)
    cores = int(spark.sparkContext.getConf().get(
        "spark.cores.max", str(spark.sparkContext.defaultParallelism)
    ))
    partitions = validation_shuffle_partitions(contract, cores)
    spark.conf.set("spark.sql.shuffle.partitions", str(partitions))
    print(f"RESULT: VALIDATION_SHUFFLE_PARTITIONS={partitions}", flush=True)

    frames = open_snapshots(
        spark, contract
    )

    results = validate_schema(
        frames, contract
    )

    summary = {
        "status": "STAGING_SCHEMA_VERIFIED",
        "publication_ready": False,
        "physical_data_verified": False,
        "attempt_id": contract["attempt_id"],
        "snapshot_version": contract["snapshot_version"],
        "contract_sha256": contract["contract_sha256"],
        "artifacts_opened": len(frames),
        "tables_verified": len(results),
        "columns_verified": sum(
            item["actual_columns"]
            for item in results.values()
        ),
        "tables": results,
    }

    integrity = validate_integrity(
        frames,
        contract,
    )

    summary["integrity"] = integrity

    if integrity["status"] != "PASS":

        print(
            json.dumps(
                summary,
                indent=2,
                ensure_ascii=False,
            ),
            flush=True,
        )

        raise RuntimeError(
            "OMOP integrity validation failed"
        )

    summary["status"] = (
        "STAGING_INTEGRITY_VERIFIED"
    )

    concepts = validate_concepts(
        spark, frames, contract
    )

    summary["concept_validation"] = concepts

    if concepts["status"] != "PASS":

        print(
            json.dumps(
                summary,
                indent=2,
                ensure_ascii=False,
            ),
            flush=True,
        )

        raise RuntimeError(
            "OMOP concept validation failed"
        )

    summary["concept_validation_completed"] = True

    lineage = validate_lineage(frames, contract)
    quarantine = validate_quarantine(frames, contract)

    summary["lineage_validation"] = lineage
    summary["quarantine_validation"] = quarantine

    if (
        lineage["status"] != "PASS"
        or quarantine["status"] != "PASS"
    ):
        print(
            json.dumps(summary, indent=2, ensure_ascii=False),
            flush=True,
        )
        raise RuntimeError(
            "Lineage or quarantine validation failed"
        )

    summary["lineage_validation_completed"] = True
    summary["quarantine_validation_completed"] = True

    summary["omop_data_scan_completed"] = True

    return frames, summary


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--contract",
        required=True,
    )

    args = parser.parse_args()

    contract = load_contract(args.contract)

    spark = create_spark_session(
        "MedHarmoniQ-Staging-Validation-V4"
    )

    spark.sparkContext.setLogLevel("WARN")

    spark.conf.set(
        "spark.sql.files.ignoreMissingFiles",
        "false",
    )

    spark.conf.set(
        "spark.sql.files.ignoreCorruptFiles",
        "false",
    )

    spark.conf.set(
        "spark.sql.session.timeZone",
        "UTC",
    )

    spark.conf.set(
        "spark.sql.adaptive.enabled",
        "true",
    )

    try:

        _, summary = execute(
            spark, contract
        )

        print(
            json.dumps(
                summary,
                indent=2,
                ensure_ascii=False,
            ),
            flush=True,
        )

        print(
            "VALIDATION_RESULT_JSON="
            + json.dumps(
                summary,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ),
            flush=True,
        )

        print(
            "===== SPARK SCHEMA AND INTEGRITY VALIDATION PASSED =====",
            flush=True,
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
