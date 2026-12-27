"""Read-only acceptance test for the Spark V4 Bronze reader."""

import argparse
from time import perf_counter

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from spark_mapping_v4 import (
    load_execution_plan,
    executable_datasets,
    read_mapped_dataset,
)


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()

    plan = load_execution_plan(args.plan)

    spark = create_spark_session(
        "MedHarmoniQ-V4-Reader-Probe"
    )

    spark.sparkContext.setLogLevel("WARN")

    total = 0
    processed = 0
    start = perf_counter()

    try:
        for dataset in executable_datasets(plan):

            mapped = read_mapped_dataset(
                spark, dataset
            )

            actual = mapped.count()
            expected = dataset["source"]["total_rows"]

            if actual != expected:
                raise RuntimeError(
                    f"Row count mismatch: "
                    f"{dataset['dataset_id']}"
                )

            if set(mapped.columns) != set(dataset["columns"]):
                raise RuntimeError("Semantic projection mismatch")

            total += actual
            processed += 1

            print("[PASS]", dataset["dataset_id"])
            print("Format:", dataset["source"]["format"])
            print("Rows:", actual)
            print("Semantic columns:", len(mapped.columns))
            print("Executable tables:", dataset["tables"])

        print("\n===== SPARK READER SUMMARY =====")
        print("Plan status:", plan["status"])
        print("Datasets processed:", processed)
        print("Rows processed:", total)
        print(
            "Datasets skipped:",
            plan["dataset_count"] - processed,
        )
        print("Elapsed:", round(perf_counter() - start, 2), "s")
        print("===== SPARK READER ACCEPTANCE PASSED =====")

    finally:
        finish_spark_session(spark)


if __name__ == "__main__":
    main()
