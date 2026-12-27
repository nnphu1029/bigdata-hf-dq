"""Explicit OMOP vocabulary schema shared by host and Spark."""

SCHEMA_VERSION = 1

CSV_OPTIONS = {
    "quote": "",
    "header": "true",
    "sep": "\t",
    "encoding": "UTF-8",
    "dateFormat": "yyyyMMdd",
    "mode": "FAILFAST",
    "enforceSchema": "false",
    "nullValue": "",
    "ignoreLeadingWhiteSpace": "false",
    "ignoreTrailingWhiteSpace": "false",
}

# Column name, Spark type, nullable.
SCHEMAS = {
    "CONCEPT": (
        ("concept_id", "integer", False),
        ("concept_name", "string", False),
        ("domain_id", "string", False),
        ("vocabulary_id", "string", False),
        ("concept_class_id", "string", False),
        ("standard_concept", "string", True),
        ("concept_code", "string", False),
        ("valid_start_date", "date", False),
        ("valid_end_date", "date", False),
        ("invalid_reason", "string", True),
    ),

    "CONCEPT_RELATIONSHIP": (
        ("concept_id_1", "integer", False),
        ("concept_id_2", "integer", False),
        ("relationship_id", "string", False),
        ("valid_start_date", "date", False),
        ("valid_end_date", "date", False),
        ("invalid_reason", "string", True),
    ),

    "VOCABULARY": (
        ("vocabulary_id", "string", False),
        ("vocabulary_name", "string", False),
        ("vocabulary_reference", "string", True),
        ("vocabulary_version", "string", True),
        ("vocabulary_concept_id", "integer", False),
    ),

    "DOMAIN": (
        ("domain_id", "string", False),
        ("domain_name", "string", False),
        ("domain_concept_id", "integer", False),
    ),

    "RELATIONSHIP": (
        ("relationship_id", "string", False),
        ("relationship_name", "string", False),
        ("is_hierarchical", "string", False),
        ("defines_ancestry", "string", False),
        ("reverse_relationship_id", "string", False),
        ("relationship_concept_id", "integer", False),
    ),

    "CONCEPT_CLASS": (
        ("concept_class_id", "string", False),
        ("concept_class_name", "string", False),
        ("concept_class_concept_id", "integer", False),
    ),
}

PRIMARY_KEYS = {
    "CONCEPT": ("concept_id",),
    "CONCEPT_RELATIONSHIP": (
        "concept_id_1",
        "concept_id_2",
        "relationship_id",
    ),
    "VOCABULARY": ("vocabulary_id",),
    "DOMAIN": ("domain_id",),
    "RELATIONSHIP": ("relationship_id",),
    "CONCEPT_CLASS": ("concept_class_id",),
}


def schema_document():
    return {
        "schema_version": SCHEMA_VERSION,
        "csv_options": CSV_OPTIONS,
        "tables": SCHEMAS,
        "primary_keys": PRIMARY_KEYS,
    }


def spark_schema(table):
    # Lazy import: PySpark is only required in Data Plane.
    from pyspark.sql import types as T

    types = {
        "integer": T.IntegerType(),
        "string": T.StringType(),
        "date": T.DateType(),
    }

    return T.StructType([
        T.StructField(
            name,
            types[data_type],
            nullable,
        )
        for name, data_type, nullable in SCHEMAS[table]
    ])
