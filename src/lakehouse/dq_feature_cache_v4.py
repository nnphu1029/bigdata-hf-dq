"""Run-scoped cache of the committed measurement analysis Delta snapshot."""

from pyspark import StorageLevel

_active = False
_entry = None

COLUMNS = (
    "measurement_concept_id", "feature_name", "canonical_unit",
    "canonical_value", "analysis_period", "analysis_eligible",
    "enable_psi", "enable_model", "person_id", "measurement_year",
    "measurement_date", "batch_id", "dq_run_id", "publication_sha256",
)


def begin():
    global _active
    if _active or _entry is not None:
        raise RuntimeError("DQ feature cache already active")
    _active = True


def open_analysis(spark, path):
    global _entry
    if _entry is not None:
        context, previous_path, frame = _entry
        if context is not spark.sparkContext or previous_path != path:
            raise RuntimeError("DQ feature cache identity mismatch")
        print("RESULT: MEASUREMENT_ANALYSIS CACHE HIT", flush=True)
        return frame
    frame = (
        spark.read.format("delta").option("versionAsOf", 0).load(path)
        .select(*COLUMNS)
    )
    if _active:
        frame.persist(StorageLevel.MEMORY_AND_DISK)
        _entry = (spark.sparkContext, path, frame)
        print("RESULT: MEASUREMENT_ANALYSIS CACHE CREATED", flush=True)
    return frame


def retained():
    return _active and _entry is not None


def release():
    global _entry
    entry, _entry = _entry, None
    if entry is not None:
        entry[2].unpersist()


def end():
    global _active
    try:
        release()
    finally:
        _active = False
