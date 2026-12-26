import socket
import time
from uuid import uuid4

from spark_session import (
    create_spark_session,
    finish_spark_session,
)

from pyspark.sql import functions as F


def inspect_partition(iterator):
    import socket
    import time

    count = sum(1 for _ in iterator)

    time.sleep(1)

    yield socket.gethostname(), count


def main():
    started = time.perf_counter()

    spark = create_spark_session("optimized-spark-test")
    spark.sparkContext.setLogLevel("WARN")

    test_id = uuid4().hex
    base = f"s3a://bronze/_smoke_tests/{test_id}"

    try:
        sc = spark.sparkContext

        print("SPARK VERSION:", spark.version)
        print("SPARK MASTER:", sc.master)

        # 1. Verify local dependencies on driver

        jvm = sc._jvm

        loader = (
            jvm.java.lang.Thread.currentThread()
            .getContextClassLoader()
        )

        for name in [
            "org.apache.hadoop.fs.s3a.S3AFileSystem",
            "com.amazonaws.services.s3.AmazonS3",
            "io.delta.tables.DeltaTable",
            "io.delta.storage.LogStore",
        ]:
            cls = loader.loadClass(name)

            location = (
                cls.getProtectionDomain()
                .getCodeSource()
                .getLocation()
                .toString()
            )

            print("CLASS:", name)
            print("LOCATION:", location)

            assert "/spark-dependencies/" in location

        print("DRIVER CLASSPATH: PASS")

        # 2. Distributed execution

        results = (
            sc.parallelize(range(1200), 24)
            .mapPartitions(inspect_partition)
            .collect()
        )

        workers = {}

        for host, count in results:
            workers[host] = workers.get(host, 0) + count

        for host, count in sorted(workers.items()):
            print("WORKER:", host, "| RECORDS:", count)

        assert sum(workers.values()) == 1200
        assert len(workers) >= 2, workers

        print("DISTRIBUTED EXECUTION: PASS")

        # 3. Read existing Bronze data

        source = (
            "s3a://bronze/raw/source=vn_hospital/"
            "batch_id=f6030c95153045fea66a143b68916598/"
            "part-00000.csv"
        )

        bronze_df = (
            spark.read
            .option("header", True)
            .csv(source)
        )

        assert bronze_df.count() == 1010

        print("S3 BRONZE READ: PASS")

        # 4. Distributed Parquet write/read

        df = (
            spark.range(0, 1200, numPartitions=6)
            .withColumn("value", F.col("id") * 2)
        )

        parquet_path = base + "/parquet"

        df.write.mode("error").parquet(parquet_path)

        parquet_df = spark.read.parquet(parquet_path)

        assert parquet_df.count() == 1200

        print("S3 PARQUET WRITE/READ: PASS")

        # 5. Delta Lake write/read

        delta_path = base + "/delta"

        (
            df.write
            .format("delta")
            .mode("error")
            .save(delta_path)
        )

        delta_df = (
            spark.read
            .format("delta")
            .load(delta_path)
        )

        assert delta_df.count() == 1200

        assert (
            delta_df.agg(F.sum("value")).first()[0]
            == 1438800
        )

        print("DELTA WRITE/READ: PASS")

        print("OPTIMIZED SPARK: PASS")
        print(
            "ELAPSED SECONDS:",
            round(time.perf_counter() - started, 3)
        )

    finally:
        try:
            path = jvm.org.apache.hadoop.fs.Path(base)

            fs = path.getFileSystem(
                sc._jsc.hadoopConfiguration()
            )

            if fs.exists(path):
                fs.delete(path, True)

            print("TEST STORAGE CLEANUP: PASS")
        finally:
            finish_spark_session(spark)


if __name__ == "__main__":
    main()
