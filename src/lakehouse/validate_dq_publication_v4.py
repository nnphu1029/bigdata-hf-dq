"""Validate DQ artifacts before immutable publication."""

import argparse
import json

from pyspark.sql import functions as F
from row_rule_groups import shuffle_partitions

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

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

LINEAGE = [
    "batch_id",
    "dq_run_id",
    "publication_sha256",
]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def artifact_stats(df, name, valid):
    expressions = [
        F.count("*").alias("rows"),
        F.count(F.when(~valid, 1)).alias("invalid"),
    ]

    sums = {
        "rule_summary": ("issue_count",),
        "iqr_summary": ("outlier_count",),
        "issue_groups": ("issue_count",),
        "table_metrics": (
            "total_records", "affected_records"
        ),
    }

    for column in sums.get(name, ()):
        expressions.append(
            F.coalesce(
                F.sum(column), F.lit(0)
            ).alias(column)
        )

    if name == "psi_summary":
        expressions.append(
            F.count(
                F.when(F.col("psi") >= 0.10, 1)
            ).alias("flagged")
        )

    if name == "if_scores":
        expressions.append(
            F.count(
                F.when(F.col("anomaly_label") == -1, 1)
            ).alias("flagged")
        )

    if name in ("issues_detail", "issue_groups"):
        key = (
            "issue_id"
            if name == "issues_detail"
            else "group_id"
        )

        expressions.append(
            F.countDistinct(
                F.struct(F.col(key))
            ).alias("unique_ids")
        )

    if name == "issues_detail":
        engines = (
            "SPARK_SQL", "IQR",
            "PSI", "ISOLATION_FOREST"
        )

        expressions.extend(
            F.count(
                F.when(F.col("engine") == engine, 1)
            ).alias(engine)
            for engine in engines
        )

    # These two single-row summaries must still be checked for row count.
    # Carry the actual row in the same aggregate instead of rescanning.
    if name in ("if_summary", "dq_summary"):
        expressions.append(
            F.first(F.struct(*[F.col(c) for c in df.columns]),
                    ignorenulls=False).alias("_" + name)
        )

    return df.agg(*expressions)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--plan",
        default="/execution-plan.json",
    )
    args = parser.parse_args()

    with open(args.plan, encoding="utf-8") as handle:
        contract = json.load(handle)

    root = "s3a://silver/" + contract["output_prefix"]

    spark = create_spark_session(
        "MedHarmoniQ-DQ-Publication-Validation",
        profile="dq",
    )

    try:
        spark.conf.set("spark.sql.shuffle.partitions", str(shuffle_partitions(
            sum(contract["tables"].values()), spark.sparkContext.defaultParallelism
        )))
        receipts = {}
        statistics = {}
        checks = []
        pending = []

        def check(name, condition):
            require(condition, name)
            checks.append(name)
            print(f"PASS: {name}")

        def flush():
            if not pending:
                return
            # Bounded independent aggregates: no raw artifact union and
            # no Python-side collection of individual clinical records.
            combined = pending[0][2]
            for _, _, frame in pending[1:]:
                combined = combined.unionByName(frame, allowMissingColumns=True)
            rows = {row["_artifact"]: row.asDict(recursive=True)
                    for row in combined.collect()}
            require(len(rows) == len(pending), "Artifact aggregate coverage")
            for name, path, _ in pending:
                stats = rows[name]
                statistics[name] = stats
                check(f"{name}: lineage", stats["invalid"] == 0)
                receipts[name] = {
                    "path": path, "version": 0, "rows": stats["rows"], "format": "delta",
                }
                print(f"{name}: {stats['rows']} rows")
            pending.clear()

        for name, relative_path in ARTIFACTS.items():
            path = f"{root}/{relative_path}"
            df = (
                spark.read.format("delta").option("versionAsOf", 0).load(path)
            )
            valid = F.lit(True)
            for column in LINEAGE:
                require(column in df.columns, f"Missing lineage: {name}/{column}")
                valid = valid & F.col(column).eqNullSafe(F.lit(contract[column]))

            pending.append((
                name, path, artifact_stats(df, name, valid)
                .withColumn("_artifact", F.lit(name))
            ))
            if len(pending) == 4:
                flush()
        flush()

        def count(name):
            return receipts[name]["rows"]

        def sum_column(name, column):
            return statistics[name][column]

        # Verify cross-artifact consistency.

        detector_counts = {
            "SPARK_SQL": count("rule_issues"),
            "IQR": count("iqr_issues"),
            "PSI": count("psi_issues"),
            "ISOLATION_FOREST": count("if_issues"),
        }

        total = sum(detector_counts.values())

        check(
            "Rule summary consistency",
            sum_column(
                "rule_summary", "issue_count"
            ) == count("rule_issues"),
        )

        check(
            "IQR summary consistency",
            sum_column(
                "iqr_summary", "outlier_count"
            ) == count("iqr_issues"),
        )

        check(
            "PSI summary consistency",
            statistics["psi_summary"]["flagged"]
            == count("psi_issues"),
        )

        check(
            "Isolation Forest summary row",
            count("if_summary") == 1,
        )

        if_summary = statistics["if_summary"]["_if_summary"]

        check(
            "Isolation Forest score coverage",
            if_summary["scored_n"]
            == if_summary["current_n"]
            == count("if_scores"),
        )

        check(
            "Isolation Forest anomaly count",
            if_summary["anomaly_count"]
            == count("if_issues")
            == statistics["if_scores"]["flagged"],
        )

        check(
            "Measurement feature coverage",
            count("measurement_analysis")
            == contract["tables"]["measurement"],
        )

        check(
            "Consolidation count",
            count("issues_detail") == total,
        )

        check(
            "Group count consistency",
            sum_column(
                "issue_groups", "issue_count"
            ) == total,
        )

        actual_counts = {
            engine: statistics["issues_detail"][engine]
            for engine in detector_counts
            if statistics["issues_detail"][engine] > 0
        }

        check(
            "Detector count consistency",
            sum(actual_counts.values()) == total
            and actual_counts == {
                k: v
                for k, v in detector_counts.items()
                if v > 0
            },
        )

        check(
            "Unique issue IDs",
            statistics["issues_detail"]["unique_ids"]
            == total,
        )

        check(
            "Unique group IDs",
            statistics["issue_groups"]["unique_ids"]
            == count("issue_groups"),
        )

        check(
            "DQ summary row",
            count("dq_summary") == 1,
        )

        summary = statistics["dq_summary"]["_dq_summary"]

        summary.pop("computed_at", None)

        check(
            "DQ summary counts",
            summary["total_issues"] == total
            and summary["issue_groups"]
            == count("issue_groups"),
        )

        check(
            "Silver input counts",
            summary["total_people"]
            == contract["tables"]["person"]
            and summary["total_records"]
            == sum(contract["tables"].values()),
        )

        check(
            "Patient count consistency",
            summary["clean_people"]
            + summary["affected_people"]
            == summary["total_people"],
        )

        expected_score = (
            round(
                100.0 * summary["clean_people"]
                / summary["total_people"],
                2,
            )
            if summary["total_people"] else 0.0
        )

        check(
            "DQ score consistency",
            abs(
                summary["dq_score_pct"]
                - expected_score
            ) <= 1e-9,
        )

        check(
            "Table metric counts",
            sum_column(
                "table_metrics", "total_records"
            ) == summary["total_records"]
            and sum_column(
                "table_metrics", "affected_records"
            ) == summary["affected_records"],
        )

        check(
            "Quarantine and partial lineage",
            summary["partial"] == contract["partial"]
            and summary["record_quarantine_count"]
            == contract["record_quarantine_count"],
        )

        # Verify model directories and Spark ML metadata.

        jvm = spark._jvm
        hadoop = (
            spark.sparkContext
            ._jsc.hadoopConfiguration()
        )

        model_receipts = {}

        for name, relative_path in MODELS.items():

            path = f"{root}/{relative_path}"

            metadata_path = jvm.org.apache.hadoop.fs.Path(
                f"{path}/metadata"
            )

            fs = metadata_path.getFileSystem(hadoop)

            check(
                f"{name}: model metadata",
                fs.exists(metadata_path),
            )

            model_receipts[name] = {
                "path": path,
                "format": "spark_ml",
            }

        report = {
            "schema_version": 1,
            "status": "VALIDATED",
            "source": contract["source"],
            "approval_id": contract["approval_id"],
            "attempt_id": contract["attempt_id"],
            **{
                c: contract[c]
                for c in LINEAGE
            },
            "output_prefix": contract["output_prefix"],
            "artifacts": receipts,
            "models": model_receipts,
            "detector_counts": detector_counts,
            "summary": summary,
            "checks": checks,
        }

        spark.createDataFrame(
            [(json.dumps(report, allow_nan=False),)],
            "value STRING",
        ).coalesce(1).write.mode(
            "errorifexists"
        ).text(
            f"{root}/publication_validation"
        )

        print("\n========== PUBLICATION VALIDATION ==========")
        print("DELTA ARTIFACTS:", len(receipts))
        print("ML MODELS:", len(model_receipts))
        print("CHECKS PASSED:", len(checks))
        print("TOTAL ISSUES:", total)
        print("DQ SCORE:", summary["dq_score_pct"])
        print("PUBLICATION VALIDATION: SUCCESS")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
