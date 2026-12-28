"""Synchronize a verified DQ manifest to PostgreSQL."""

import json

from spark_session import (
    create_spark_session,
    finish_spark_session,
)
from dq_serving_publisher_v4 import publish


class VerifiedManifestReader:

    def __init__(self, manifest):
        self.manifest = manifest

    def open_artifact(self, spark, name):
        artifact = self.manifest["artifacts"][name]

        return (
            spark.read.format("delta")
            .option("versionAsOf", artifact["version"])
            .load(artifact["path"])
        )


def main():
    with open("/execution-plan.json", encoding="utf-8") as f:
        plan = json.load(f)

    spark = create_spark_session(
        "MedHarmoniQ-DQ-Serving",
        profile="dq",
    )

    spark.sparkContext.setLogLevel("WARN")
    spark.conf.set("spark.sql.session.timeZone", "UTC")

    try:
        reader = VerifiedManifestReader(plan["manifest"])

        result = publish(spark, reader, plan["jdbc"])

        print("SERVING RESULT:", json.dumps(result))
        print("DQ SERVING SYNC: SUCCESS")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
