from spark_session import (
    create_spark_session,
    finish_spark_session
)

from source_reader import read_source


spark = create_spark_session(
    "MedHarmoniQ-SourceReader-Test"
)

spark.sparkContext.setLogLevel("WARN")

cases = [
    (
        "GENERATOR CSV",
        "s3a://bronze/landing/"
        "source=vn_hospital/"
        "batch_id=f6030c95153045fea66a143b68916598/"
        "part-00000.csv",
        1010
    ),
    (
        "UPLOAD CSV",
        "s3a://bronze/landing/"
        "source=test_api/"
        "batch_id=62140815a85e4ed892f779ab6a636429/"
        "patients.csv",
        2
    ),
    (
        "UPLOAD JSONL",
        "s3a://bronze/landing/"
        "source=test_api/"
        "batch_id=62140815a85e4ed892f779ab6a636429/"
        "patients.jsonl",
        2
    )
]

try:
    print("SPARK VERSION:", spark.version)
    print("DEFAULT PARALLELISM:",
          spark.sparkContext.defaultParallelism)

    for name, path, expected in cases:
        df = read_source(spark, path)

        actual = df.count()

        print(f"\n===== {name} =====")
        print("ROWS:", actual)
        print("COLUMNS:", len(df.columns))
        print("PARTITIONS:",
              df.rdd.getNumPartitions())

        assert actual == expected, (
            f"{name}: expected {expected}, "
            f"got {actual}"
        )

        print("RESULT: PASS")

    print("\nSOURCE READER: PASS")

finally:
    finish_spark_session(spark)
