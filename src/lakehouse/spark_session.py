import os
from pyspark.sql import SparkSession


_group_root = None


def _builder(app_name, *, with_storage=True):
    builder = (
        SparkSession.builder.appName(app_name)
        .config("spark.sql.extensions",
                "io.delta.sql.DeltaSparkSessionExtension")
        .config("spark.sql.catalog.spark_catalog",
                "org.apache.spark.sql.delta.catalog.DeltaCatalog")
    )
    if with_storage:
        builder = (
            builder
            .config("spark.hadoop.fs.s3a.endpoint", os.environ["S3_ENDPOINT_URL"])
            .config("spark.hadoop.fs.s3a.access.key", os.environ["AWS_ACCESS_KEY_ID"])
            .config("spark.hadoop.fs.s3a.secret.key", os.environ["AWS_SECRET_ACCESS_KEY"])
            .config("spark.hadoop.fs.s3a.path.style.access", "true")
            .config("spark.hadoop.fs.s3a.connection.ssl.enabled", "false")
            .config("spark.hadoop.fs.s3a.aws.credentials.provider",
                    "org.apache.hadoop.fs.s3a.SimpleAWSCredentialsProvider")
        )
    return builder


def _options(profile):
    if profile == "default":
        return {"spark.sql.shuffle.partitions": "8",
                "spark.databricks.delta.snapshotPartitions": "2"}
    if profile == "dq":
        return {
            "spark.sql.shuffle.partitions": "16",
            "spark.databricks.delta.snapshotPartitions": "4",
            "spark.sql.adaptive.enabled": "true",
            "spark.sql.adaptive.coalescePartitions.enabled": "true",
            "spark.sql.adaptive.skewJoin.enabled": "true",
            "spark.sql.session.timeZone": "UTC",
        }
    if profile == "export":
        return {"spark.sql.session.timeZone": "UTC"}
    raise ValueError("Unknown Spark session profile")


def create_spark_session(app_name, *, profile="default"):
    options = _options(profile)
    if _group_root is None:
        builder = _builder(app_name, with_storage=(profile != "export"))
        for key, value in options.items():
            builder = builder.config(key, value)
        return builder.getOrCreate()

    # A fresh SQL session isolates runtime SQL config and temp views.
    # Only the SparkContext/executors are shared.
    spark = _group_root.newSession()
    for key, value in options.items():
        spark.conf.set(key, value)
    # The detector export sets the shared Hadoop SSL configuration.
    # Restore the original storage configuration for the following stage.
    if profile != "export":
        spark.sparkContext._jsc.hadoopConfiguration().set(
            "fs.s3a.connection.ssl.enabled", "false")
    return spark


def begin_group(app_name):
    global _group_root
    if _group_root is not None:
        raise RuntimeError("Spark group already active")
    _group_root = _builder(app_name).getOrCreate()
    _group_root.sparkContext.setLogLevel("WARN")


def finish_spark_session(spark):
    if _group_root is None:
        spark.stop()
    else:
        # Never carry cached intermediate DataFrames between logical jobs.
        spark.catalog.clearCache()


def end_group():
    global _group_root
    root, _group_root = _group_root, None
    if root is not None:
        root.stop()
