"""Export version-pinned DQ artifacts for PostgreSQL serving."""

import json
import re

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

ARTIFACTS = (
    "issues_detail",
    "issue_groups",
    "table_metrics",
)


def main():
    with open("/execution-plan.json", encoding="utf-8") as f:
        plan = json.load(f)

    run_id = plan["dq_run_id"]
    export_id = plan["export_id"]

    for value in (run_id, export_id):
        if not re.fullmatch(r"[a-f0-9]{32}", value):
            raise ValueError("Invalid export identity")

    root = (
        "s3a://silver/_serving_staging/"
        f"{run_id}/{export_id}"
    )

    spark = create_spark_session(
        "MedHarmoniQ-DQ-Serving-Export",
        profile="dq",
    )

    try:
        spark.conf.set("spark.sql.session.timeZone", "UTC")

        for name in ARTIFACTS:
            artifact = plan["artifacts"][name]

            if not artifact["path"].startswith("s3a://silver/"):
                raise ValueError("Invalid artifact path")

            version = artifact["version"]

            if type(version) is not int or version < 0:
                raise ValueError("Invalid Delta version")

            df = (
                spark.read.format("delta")
                .option("versionAsOf", version)
                .load(artifact["path"])
            )

            print("ARTIFACT:", name)
            print("SCHEMA:", df.schema.simpleString())

            (
                df.write
                .mode("errorifexists")
                .option("ignoreNullFields", "false")
                .option("compression", "gzip")
                .json(f"{root}/{name}")
            )

            print("EXPORTED:", name)

        print("DQ SERVING EXPORT: SUCCESS")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
