"""Prepare one verified manual correction context."""

import csv
import hashlib
import json

from pathlib import Path

from pyspark.sql import functions as F

from source_verification_v4 import (
    open_delta,
    resolve_lineage,
)

from bronze_evidence_v4 import lookup_bronze

from vocabulary_resolver import VocabularyResolver

from spark_session import (
    create_spark_session,
    finish_spark_session,
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    with open(
        "/execution-plan.json",
        encoding="utf-8",
    ) as handle:
        plan = json.load(handle)

    spark = create_spark_session(
        "MedHarmoniQ-ManualContext-V4",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")

    try:

        candidates = open_delta(
            spark,
            plan["candidate_artifact"],
        ).filter(
            (F.col("status") == "PENDING_HUMAN_REVIEW")
            & (F.col("bronze_status") == "BRONZE_MATCHED")
        )

        if plan.get("issue_id"):

            selected = candidates.filter(
                F.col("issue_id") == plan["issue_id"]
            ).take(2)

        else:

            selected = candidates.filter(
                F.col("kind") == plan["kind"]
            ).orderBy("issue_id").take(1)

        require(
            len(selected) == 1,
            "Expected one available candidate",
        )

        candidate = selected[0].asDict()

        mid = int(candidate["record_id"])

        rows = open_delta(
            spark,
            plan["measurement_artifact"],
        ).filter(
            F.col("measurement_id") == mid
        ).select(
            *plan["measurement_columns"]
        ).take(2)

        require(
            len(rows) == 1,
            "Invalid Silver snapshot",
        )

        before = rows[0].asDict()

        require(
            before["person_id"] == candidate["person_id"],
            "Patient identity mismatch",
        )

        print("[PASS] Candidate and Silver snapshot")

        resolved = resolve_lineage(
            spark,
            plan["correction"],
        ).filter(
            F.col("issue_id") == candidate["issue_id"]
        )

        evidence = lookup_bronze(
            spark,
            resolved,
            plan["mapping_plan"],
        ).take(2)

        require(
            len(evidence) == 1,
            "Ambiguous source evidence",
        )

        source = evidence[0].asDict()

        require(
            source["bronze_status"] == "BRONZE_MATCHED"
            and source["dataset_id"] == candidate["dataset_id"]
            and source["source_record_id"]
            == candidate["source_record_id"],
            "Source identity changed",
        )

        source_json = source["source_values_json"]

        require(
            isinstance(source_json, str),
            "Missing source evidence",
        )

        evidence_sha = hashlib.sha256(
            source_json.encode("utf-8")
        ).hexdigest()

        require(
            evidence_sha == candidate["evidence_sha256"],
            "Source evidence changed",
        )

        print("[PASS] Bronze evidence fingerprint")

        # Extract only the matching measurement slot.

        from spark_mapping_v4 import executable_datasets

        dataset = [
            item
            for item in executable_datasets(
                plan["mapping_plan"]
            )
            if item["dataset_id"] == candidate["dataset_id"]
        ]

        require(
            len(dataset) == 1,
            "Approved dataset not found",
        )

        label = before["measurement_source_value"]

        slots = [
            item
            for item in dataset[0]["measurements"]
            if item["label"] == label
        ]

        require(
            len(slots) == 1,
            "Measurement mapping is ambiguous",
        )

        slot = slots[0]

        values = json.loads(source_json)

        require(
            slot["slot"] in values,
            "Approved measurement slot missing",
        )

        unit_slot = slot.get("unit_col_slot")

        source_context = {
            "measurement_slot": slot["slot"],
            "raw_value": values.get(slot["slot"]),
            "raw_unit": (
                values.get(unit_slot)
                if unit_slot else slot["unit"]
            ),
            "range_low": values.get(
                slot.get("range_low_slot")
            ),
            "range_high": values.get(
                slot.get("range_high_slot")
            ),
        }

        print("[PASS] Approved measurement mapping")

        # Resolve permitted unit concepts using
        # the existing B2 vocabulary resolver.

        unit_path = Path(
            "/jobs/dq_config/unit_mapping.csv"
        )

        require(
            hashlib.sha256(unit_path.read_bytes()).hexdigest()
            == plan["unit_config_sha256"],
            "Unit configuration changed",
        )

        with unit_path.open(
            encoding="utf-8",
            newline="",
        ) as handle:

            unit_rows = [
                (
                    row["measurement_source_value"],
                    row["source_unit"],
                )
                for row in csv.DictReader(handle)
                if row["measurement_source_value"] == label
                and row["source_unit"]
            ]

        require(
            bool(unit_rows),
            "No approved unit configuration",
        )

        unit_options = spark.createDataFrame(
            sorted(set(unit_rows)),
            """
            measurement_source_value STRING,
            unit_source_value STRING
            """,
        )

        vocabulary = VocabularyResolver(spark)

        options = [
            {
                "label": row["measurement_source_value"],
                "source_unit": row["unit_source_value"],
                "unit_concept_id": row["unit_concept_id"],
            }
            for row in vocabulary.resolve_measurement(
                unit_options
            ).select(
                "measurement_source_value",
                "unit_source_value",
                "unit_concept_id",
            ).collect()
        ]

        print("[PASS] Vocabulary unit resolution")

        context = {
            "context_id": plan["context_id"],
            "candidate": candidate,
            "before_row": before,
            "source_context": source_context,
            "source_evidence_sha256": evidence_sha,
            "unit_options": options,
            "selection_manifest_sha256":
                plan["selection_manifest_sha256"],
            "unit_config_sha256":
                plan["unit_config_sha256"],
            "delta_version":
                plan["measurement_artifact"]["version"],
        }

        payload = json.dumps(
            context,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
            allow_nan=False,
        )

        spark.createDataFrame(
            [{
                "context_json": payload,
                "context_sha256": hashlib.sha256(
                    payload.encode("utf-8")
                ).hexdigest(),
            }]
        ).coalesce(1).write.mode(
            "errorifexists"
        ).json(
            "s3a://silver/"
            + plan["context_prefix"]
            + "/data"
        )

        print("[PASS] Manual edit context prepared")
        print("UNIT OPTIONS:", len(options))
        print("CDM MUTATIONS: 0")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
