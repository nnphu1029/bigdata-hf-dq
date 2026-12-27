"""Semantic validation for staged OMOP vocabulary."""

from __future__ import annotations

import argparse
import json
import re
from datetime import date

from pyspark.sql import functions as F
from pyspark import StorageLevel

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from validate_vocabulary_integrity import (
    read_report,
    require,
)

from validate_vocabulary_references import (
    open_tables,
)


REQUIRED_VOCABULARIES = [
    "Gender",
    "Race",
    "Ethnicity",
    "ICD10",
    "SNOMED",
    "LOINC",
    "RxNorm",
    "RxNorm Extension",
    "UCUM",
    "Type Concept",
]


def emit(result):
    print(
        json.dumps(result, indent=2, default=str),
        flush=True,
    )
    return result


def count_if(condition):
    return F.count(F.when(condition, 1))


def check(check_id, name, violations):
    return emit({
        "check_id": check_id,
        "name": name,
        "status": (
            "PASS"
            if violations == 0
            else "REVIEW_REQUIRED"
        ),
        "violations": violations,
    })


def active(frame, as_of):
    day = F.lit(as_of).cast("date")

    return frame.filter(
        F.col("invalid_reason").isNull()
        & (F.col("valid_start_date") <= day)
        & (F.col("valid_end_date") >= day)
    )


def execute(spark, version, attempt, as_of):
    prefix = (
        "s3a://reference/omop/vocabulary/delta/"
        f"version={version}/attempt={attempt}"
    )

    report = read_report(spark, prefix)

    require(
        report["status"] == "VOCABULARY_DELTA_STAGED"
        and report["version_id"] == version
        and report["attempt_id"] == attempt
        and report["publication_ready"] is False,
        "Invalid staging identity",
    )

    frames = open_tables(spark, prefix, report)

    concept = frames["CONCEPT"]
    relations = frames["CONCEPT_RELATIONSHIP"]
    relationship = frames["RELATIONSHIP"]

    results = []

    # SV01 and SV02: one aggregate scan.
    metrics = concept.agg(
        count_if(
            F.col("standard_concept").isNotNull()
            & ~F.col("standard_concept").isin("S", "C")
        ).alias("invalid_standard"),

        count_if(
            F.col("invalid_reason").isNotNull()
            & ~F.col("invalid_reason").isin("D", "U")
        ).alias("invalid_reason"),
    ).first()

    results.append(check(
        "SV01",
        "Concept standard flags",
        metrics["invalid_standard"],
    ))

    results.append(check(
        "SV02",
        "Concept invalid reason",
        metrics["invalid_reason"],
    ))

    # SV03: relationship invalid reason.
    invalid_relations = relations.filter(
        F.col("invalid_reason").isNotNull()
        & ~F.col("invalid_reason").isin("D", "U")
    ).count()

    results.append(check(
        "SV03",
        "Relationship invalid reason",
        invalid_relations,
    ))

    # SV04: relationship flags.
    invalid_flags = relationship.filter(
        F.col("is_hierarchical").isNull()
        | ~F.col("is_hierarchical").isin("0", "1")
        | F.col("defines_ancestry").isNull()
        | ~F.col("defines_ancestry").isin("0", "1")
    ).count()

    results.append(check(
        "SV04",
        "Relationship flags",
        invalid_flags,
    ))

    # SV05: reverse relationship consistency.
    left = relationship.alias("a")
    right = F.broadcast(
        relationship.alias("b")
    )

    inconsistent = left.join(
        right,
        F.col("a.reverse_relationship_id")
        == F.col("b.relationship_id"),
        "left",
    ).filter(
        F.col("b.relationship_id").isNull()
        | (
            F.col("b.reverse_relationship_id")
            != F.col("a.relationship_id")
        )
    ).count()

    results.append(check(
        "SV05",
        "Reverse relationship consistency",
        inconsistent,
    ))

    # SV06: active standard concept distribution.
    standard = (
        active(concept, as_of)
        .filter(F.col("standard_concept") == "S")
        .select("concept_id", "domain_id")
        .persist(StorageLevel.MEMORY_AND_DISK)
    )

    try:
        distribution = [
            row.asDict()
            for row in standard
            .groupBy("domain_id")
            .count()
            .orderBy(F.desc("count"))
            .collect()
        ]

        results.append(emit({
            "check_id": "SV06",
            "status": "PROFILED",
            "name": "Active standard concept domains",
            "distribution": distribution,
        }))

        # SV07: vocabulary coverage.
        inventory = {
            row["vocabulary_id"]
            for row in frames["VOCABULARY"]
            .select("vocabulary_id")
            .collect()
        }

        coverage = {
            row["vocabulary_id"]: row["count"]
            for row in active(concept, as_of)
            .filter(
                F.col("vocabulary_id").isin(
                    REQUIRED_VOCABULARIES
                )
            )
            .groupBy("vocabulary_id")
            .count()
            .collect()
        }

        missing = [
            name
            for name in REQUIRED_VOCABULARIES
            if name not in inventory
            or coverage.get(name, 0) == 0
        ]

        results.append(emit({
            "check_id": "SV07",
            "status": (
                "PASS"
                if not missing
                else "REVIEW_REQUIRED"
            ),
            "name": "Required vocabulary coverage",
            "active_concepts": coverage,
            "missing_vocabularies": missing,
        }))

        # SV08: active Maps to relationships.
        maps = (
            active(relations, as_of)
            .filter(
                F.col("relationship_id") == "Maps to"
            )
            .select(
                "concept_id_1",
                "concept_id_2",
            )
            .persist(StorageLevel.MEMORY_AND_DISK)
        )

        try:
            targets = standard.select(
                F.col("concept_id").alias(
                    "concept_id_2"
                )
            )

            map_count = maps.count()

            invalid_targets = maps.join(
                targets,
                "concept_id_2",
                "left_anti",
            ).count()

            results.append(emit({
                "check_id": "SV08",
                "name": "Active Maps to targets",
                "status": (
                    "PASS"
                    if map_count > 0
                    and invalid_targets == 0
                    else "REVIEW_REQUIRED"
                ),
                "active_maps": map_count,
                "non_active_standard_targets":
                    invalid_targets,
                "eligible_maps":
                    map_count - invalid_targets,
            }))

            # SV09: mapping cardinality.
            cardinality = (
                maps.join(
                    targets,
                    "concept_id_2",
                    "left_semi",
                )
                .groupBy("concept_id_1")
                .agg(
                    F.countDistinct(
                        "concept_id_2"
                    ).alias("target_count")
                )
            )

            stats = cardinality.agg(
                F.count("*").alias("mapped_sources"),
                count_if(
                    F.col("target_count") == 1
                ).alias("single_target_sources"),
                count_if(
                    F.col("target_count") > 1
                ).alias("multiple_target_sources"),
                F.max("target_count").alias(
                    "maximum_targets"
                ),
            ).first().asDict()

            results.append(emit({
                "check_id": "SV09",
                "name": "Mapping cardinality",
                "status": "PROFILED",
                **stats,
            }))

        finally:
            maps.unpersist()

    finally:
        standard.unpersist()

    review = [
        item["check_id"]
        for item in results
        if item["status"] == "REVIEW_REQUIRED"
    ]

    summary = {
        "status": (
            "VOCABULARY_SEMANTICS_VERIFIED"
            if not review
            else "VOCABULARY_SEMANTICS_REVIEW_REQUIRED"
        ),
        "version_id": version,
        "attempt_id": attempt,
        "as_of_date": as_of,
        "checks_executed": len(results),
        "checks_passed": sum(
            item["status"] == "PASS"
            for item in results
        ),
        "checks_profiled": sum(
            item["status"] == "PROFILED"
            for item in results
        ),
        "checks_requiring_review": review,
        "publication_ready": False,
        "results": results,
    }

    print(
        "\n===== SEMANTIC VALIDATION SUMMARY =====",
        flush=True,
    )

    emit(summary)

    print(
        "===== SEMANTIC VALIDATION COMPLETED =====",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--version", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument("--as-of", required=True)

    args = parser.parse_args()

    require(
        re.fullmatch(
            r"[0-9a-f]{64}", args.version
        ) is not None,
        "Invalid version",
    )

    require(
        re.fullmatch(
            r"[0-9a-f]{32}", args.attempt
        ) is not None,
        "Invalid attempt",
    )

    as_of = date.fromisoformat(
        args.as_of
    ).isoformat()

    spark = create_spark_session(
        "MedHarmoniQ-Vocabulary-Semantics"
    )

    try:
        spark.sparkContext.setLogLevel("WARN")

        settings = {
            "spark.sql.session.timeZone": "UTC",
            "spark.sql.adaptive.enabled": "true",
            "spark.sql.adaptive.coalescePartitions.enabled": "true",
            "spark.sql.adaptive.skewJoin.enabled": "true",
            "spark.sql.shuffle.partitions": "48",
            "spark.sql.autoBroadcastJoinThreshold": "-1",
            "spark.sql.adaptive.autoBroadcastJoinThreshold": "-1",
            "spark.sql.files.ignoreCorruptFiles": "false",
            "spark.sql.files.ignoreMissingFiles": "false",
        }

        for key, value in settings.items():
            spark.conf.set(key, value)

        execute(
            spark,
            args.version,
            args.attempt,
            as_of,
        )

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
