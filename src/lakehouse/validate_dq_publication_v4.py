"""Validate DQ artifacts before immutable publication."""

import argparse
import json

from pyspark.sql import functions as F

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
        frames = {}
        receipts = {}
        artifact_statistics = {}

        sum_fields = {
            "rule_summary": ["issue_count"],
            "iqr_summary": ["outlier_count"],
            "issue_groups": ["issue_count"],
            "table_metrics": [
                "total_records",
                "affected_records",
            ],
        }
        checks = []

        def check(name, condition):
            require(condition, name)
            checks.append(name)
            print(f"PASS: {name}")

        for name, relative_path in ARTIFACTS.items():

            path = f"{root}/{relative_path}"

            df = (
                spark.read.format("delta")
                .option("versionAsOf", 0)
                .load(path)
            )

            valid = F.lit(True)

            for column in LINEAGE:
                require(
                    column in df.columns,
                    f"Missing lineage: {name}/{column}",
                )

                valid = valid & F.col(column).eqNullSafe(
                    F.lit(contract[column])
                )

            expressions = [
                F.count("*").alias("rows"),
                F.count(
                    F.when(~valid, 1)
                ).alias("invalid"),
            ]

            for field in sum_fields.get(name, []):
                expressions.append(
                    F.coalesce(
                        F.sum(field), F.lit(0)
                    ).alias(f"sum_{field}")
                )

            if name == "psi_summary":
                expressions.append(
                    F.count(
                        F.when(F.col("psi") >= 0.10, 1)
                    ).alias("drift_count")
                )

            if name == "if_scores":
                expressions.append(
                    F.count(
                        F.when(F.col("anomaly_label") == -1, 1)
                    ).alias("anomaly_count")
                )

            if name == "issues_detail":
                expressions.append(
                    F.countDistinct(
                        F.struct(F.col("issue_id"))
                    ).alias("unique_issue_ids")
                )

            if name == "issue_groups":
                expressions.append(
                    F.countDistinct(
                        F.struct(F.col("group_id"))
                    ).alias("unique_group_ids")
                )

            if name in {"if_summary", "dq_summary"}:
                expressions.append(
                    F.first(
                        F.struct(*[
                            F.col(c) for c in df.columns
                        ])
                    ).alias("summary_row")
                )

            stats = df.agg(*expressions).first()
            artifact_statistics[name] = stats

            check(
                f"{name}: lineage",
                stats["invalid"] == 0,
            )

            frames[name] = df

            receipts[name] = {
                "path": path,
                "version": 0,
                "rows": stats["rows"],
                "format": "delta",
            }

            print(f"{name}: {stats['rows']} rows")

        def count(name):
            return receipts[name]["rows"]

        def sum_column(name, column):
            return artifact_statistics[name][f"sum_{column}"]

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
            artifact_statistics["psi_summary"]["drift_count"]
            == count("psi_issues"),
        )

        check(
            "Isolation Forest summary row",
            count("if_summary") == 1,
        )

        if_summary = artifact_statistics[
            "if_summary"
        ]["summary_row"].asDict()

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
            == artifact_statistics["if_scores"]["anomaly_count"],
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

        issues = frames["issues_detail"]

        actual_counts = {
            row["engine"]: row["count"]
            for row in issues.groupBy(
                "engine"
            ).count().collect()
        }

        check(
            "Detector count consistency",
            actual_counts == {
                k: v
                for k, v in detector_counts.items()
                if v > 0
            },
        )

        check(
            "Unique issue IDs",
            artifact_statistics["issues_detail"]["unique_issue_ids"]
            == total,
        )

        check(
            "Unique group IDs",
            artifact_statistics["issue_groups"]["unique_group_ids"]
            == count("issue_groups"),
        )

        check(
            "DQ summary row",
            count("dq_summary") == 1,
        )

        summary = artifact_statistics[
            "dq_summary"
        ]["summary_row"].asDict()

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
