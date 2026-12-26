import json

from pyspark.sql import functions as F

from spark_session import (
    create_spark_session,
    finish_spark_session
)

from source_reader import (
    read_source,
    quote_column
)


BASE = (
    "s3a://bronze/raw/source=test_excel/"
    "batch_id=e756e266578842c6b5aa4e0c48f87ed7/"
)


def main():
    spark = create_spark_session(
        "MedHarmoniQ-Parquet-Reader-Test"
    )

    spark.sparkContext.setLogLevel("WARN")

    try:
        rows = (
            spark.read
            .text(
                BASE + "datasets.json",
                wholetext=True
            )
            .take(2)
        )

        assert len(rows) == 1

        manifest = json.loads(rows[0]["value"])

        assert manifest["dataset_count"] == 2

        total_records = 0

        for dataset in manifest["datasets"]:

            path = (
                "s3a://bronze/"
                + dataset["key"]
            )

            df = read_source(
                spark,
                path,
                source_format="parquet"
            )

            assert df.columns == dataset["columns"]

            expressions = [
                F.count(F.lit(1)).alias("_records")
            ]

            expressions.extend(
                F.count(
                    F.col(quote_column(name))
                ).alias(f"_column_{index}")
                for index, name in enumerate(df.columns)
            )

            result = df.agg(*expressions).first()

            records = int(result["_records"])

            assert records == dataset["records"]

            total_records += records

            print("DATASET:", dataset["dataset_id"])
            print("SHEET:", dataset["sheet"])
            print("FORMAT:", dataset["format"])
            print("RECORDS:", records)
            print("COLUMNS:", df.columns)
            print("PARTITIONS:", df.rdd.getNumPartitions())
            print("PARQUET READ: PASS")

        assert total_records == 5

        print("TOTAL DATASETS:", manifest["dataset_count"])
        print("TOTAL RECORDS:", total_records)
        print("SPARK PARQUET READER: PASS")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
