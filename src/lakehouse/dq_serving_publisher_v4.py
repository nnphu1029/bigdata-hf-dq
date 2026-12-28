"""Atomic publication of verified DQ results to PostgreSQL."""

import hashlib
import json

from pyspark.sql import functions as F

from dq_serving_writer_v4 import DriverStreamingWriter


ARTIFACTS = (
    (
        "issues_detail",
        "findings",
        (
            "issue_id", "group_id", "engine", "category",
            "issue_type", "rule_id", "severity", "scope",
            "table_name", "record_id", "person_id",
            "event_timestamp", "evidence_json", "detected_at",
        ),
        (
            "VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR",
            "VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR",
            "VARCHAR", "VARCHAR", "BIGINT",
            "TIMESTAMP", "VARCHAR", "TIMESTAMP",
        ),
    ),
    (
        "issue_groups",
        "issue_groups",
        (
            "group_id", "engine", "category", "issue_type",
            "rule_id", "severity", "table_name",
            "issue_count", "person_count", "sample_issue_id",
        ),
        (
            "VARCHAR", "VARCHAR", "VARCHAR", "VARCHAR",
            "VARCHAR", "VARCHAR", "VARCHAR",
            "BIGINT", "BIGINT", "VARCHAR",
        ),
    ),
    (
        "table_metrics",
        "table_metrics",
        (
            "table_name", "total_records", "affected_records",
            "clean_records", "affected_rate_pct",
        ),
        (
            "VARCHAR", "BIGINT", "BIGINT",
            "BIGINT", "DOUBLE",
        ),
    ),
)


def canonical_json(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def verify_counts(writer, manifest, run_id):
    counts = {}

    for artifact, table, _, _ in ARTIFACTS:
        actual = int(writer.scalar(
            f"SELECT COUNT(*) FROM dq_serving.{table} "
            "WHERE dq_run_id = ?",
            (run_id,),
        ))

        expected = int(manifest["artifacts"][artifact]["rows"])

        if actual != expected:
            raise RuntimeError(
                f"{table}: expected={expected}, actual={actual}"
            )

        counts[table] = actual

    return counts


def publish(spark, reader, config):
    manifest = reader.manifest
    run_id = manifest["dq_run_id"]

    if manifest["status"] != "PUBLISHED":
        raise RuntimeError("DQ publication is not verified")

    manifest_sha = hashlib.sha256(
        canonical_json(manifest).encode("utf-8")
    ).hexdigest()

    writer = DriverStreamingWriter(spark, config)

    try:
        writer.execute("SET LOCAL TIME ZONE 'UTC'")
        writer.execute("SET LOCAL lock_timeout = '15s'")

        writer.scalar(
            "SELECT pg_advisory_xact_lock("
            "hashtextextended(?, 731940004))",
            (run_id,),
        )

        exists = int(writer.scalar(
            "SELECT COUNT(*) FROM dq_serving.runs "
            "WHERE dq_run_id = ?",
            (run_id,),
        ))

        if exists:
            previous = writer.scalar(
                "SELECT manifest_sha256 FROM dq_serving.runs "
                "WHERE dq_run_id = ?",
                (run_id,),
            )

            if previous != manifest_sha:
                raise RuntimeError("Immutable manifest conflict")

            counts = verify_counts(writer, manifest, run_id)
            writer.commit()

            print("SERVING REUSED:", run_id)
            return {"reused": True, "counts": counts}

        writer.insert_one(
            """
            INSERT INTO dq_serving.runs (
                dq_run_id, source, batch_id, approval_id,
                attempt_id, publication_sha256,
                manifest_sha256, partial,
                summary, detector_counts
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?,
                CAST(? AS JSONB), CAST(? AS JSONB)
            )
            """,
            (
                run_id,
                manifest["source"],
                manifest["batch_id"],
                manifest["approval_id"],
                manifest["attempt_id"],
                manifest["publication_sha256"],
                manifest_sha,
                manifest["partial"],
                canonical_json(manifest["summary"]),
                canonical_json(manifest["detector_counts"]),
            ),
            (
                "VARCHAR", "VARCHAR", "VARCHAR",
                "VARCHAR", "VARCHAR", "VARCHAR",
                "VARCHAR", "BOOLEAN",
                "VARCHAR", "VARCHAR",
            ),
        )

        for artifact, table, columns, kinds in ARTIFACTS:
            df = reader.open_artifact(spark, artifact)

            expected_lineage = {
                "dq_run_id": run_id,
                "batch_id": manifest["batch_id"],
                "publication_sha256":
                    manifest["publication_sha256"],
            }

            missing = set(expected_lineage) - set(df.columns)
            if missing:
                raise RuntimeError(
                    f"{artifact}: missing lineage {sorted(missing)}"
                )

            invalid = F.lit(False)

            for name, value in expected_lineage.items():
                invalid = invalid | (
                    ~F.col(name).eqNullSafe(F.lit(value))
                )

            # Validate lineage during the streaming write,
            # without a separate Spark scan.
            checked = df.withColumn(
                columns[0],
                F.when(
                    invalid,
                    F.raise_error(
                        F.lit("DQ artifact lineage mismatch")
                    ),
                ).otherwise(F.col(columns[0])),
            )

            count = writer.write(
                checked, table, columns, kinds, run_id
            )

            expected = int(
                manifest["artifacts"][artifact]["rows"]
            )

            if count != expected:
                raise RuntimeError(
                    f"{artifact}: row count mismatch"
                )

            print(f"STAGED {table}: {count}/{expected}")

        counts = verify_counts(writer, manifest, run_id)

        writer.commit()

        print("SERVING COMMITTED:", run_id)

        return {"reused": False, "counts": counts}

    except BaseException:
        writer.rollback()
        print("SERVING TRANSACTION: ROLLED BACK")
        raise

    finally:
        writer.close()
