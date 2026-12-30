"""Batch OMOP concept resolution using existing vocabulary."""

from pyspark.sql import functions as F

DEFAULT_PATH = (
    "s3a://reference/omop/vocabulary/delta/"
    "version=2db3d55b4402e14492360084d50a01bb35"
    "cc7e80d876bc164212461e8e22bb14/"
    "attempt=966b6f45761b446c8433fc0282fc7ad6"
)


class VocabularyResolver:

    def __init__(self, spark):

        self.spark = spark

        self.concept = (
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(f"{DEFAULT_PATH}/concept")
        )

        self.relationship = (
            spark.read.format("delta")
            .option("versionAsOf", 0)
            .load(f"{DEFAULT_PATH}/concept_relationship")
        )

        self.active = self.concept.filter(
            F.col("invalid_reason").isNull()
            & (F.col("valid_start_date") <= F.current_date())
            & (F.col("valid_end_date") >= F.current_date())
        )

        self.standard = self.active.filter(
            F.col("standard_concept") == "S"
        )

    @staticmethod
    def unique_mapping(df, key, value):

        return (
            df.groupBy(key)
            .agg(
                F.countDistinct(value).alias("_n"),
                F.min(value).alias("_resolved"),
            )
            .filter(F.col("_n") == 1)
            .drop("_n")
        )

    @staticmethod
    def icd_key(column):

        return F.regexp_replace(
            F.upper(F.trim(column)), r"\.", ""
        )

    def validate_ids(self, df, column, domain):

        lookup = (
            self.standard
            .filter(F.col("domain_id") == domain)
            .select(
                F.col("concept_id").alias("_valid_id")
            )
        )

        return (
            df.join(
                lookup,
                df[column] == lookup["_valid_id"],
                "left",
            )
            .withColumn(
                column,
                F.coalesce(
                    F.col("_valid_id"),
                    F.lit(0),
                ).cast("int"),
            )
            .drop("_valid_id")
        )

    def resolve_person(self, df):

        gender = (
            self.standard
            .filter(
                (F.col("domain_id") == "Gender")
                & F.col("concept_id").isin(8507, 8532)
            )
            .select(
                F.col("concept_id").alias("_gender_id")
            )
        )

        return (
            df.join(
                F.broadcast(gender),
                df["gender_concept_id"]
                == gender["_gender_id"],
                "left",
            )
            .withColumn(
                "gender_concept_id",
                F.coalesce(
                    F.col("_gender_id"),
                    F.lit(0),
                ).cast("int"),
            )
            .drop("_gender_id")
        )

    def resolve_condition(self, df):

        source = (
            self.active
            .filter(F.col("vocabulary_id") == "ICD10")
            .select(
                F.col("concept_id").alias("_source_id"),
                self.icd_key(
                    F.col("concept_code")
                ).alias("_code"),
            )
        )

        relations = (
            self.relationship.filter(
                (F.col("relationship_id") == "Maps to")
                & F.col("invalid_reason").isNull()
                & (
                    F.col("valid_start_date")
                    <= F.current_date()
                )
                & (
                    F.col("valid_end_date")
                    >= F.current_date()
                )
            )
            .select(
                F.col("concept_id_1").alias("_source_id"),
                F.col("concept_id_2").alias("_target_id"),
            )
        )

        targets = (
            self.standard
            .filter(F.col("domain_id") == "Condition")
            .select(
                F.col("concept_id").alias("_target_id")
            )
        )

        mapped = (
            source.join(relations, "_source_id")
            .join(targets, "_target_id")
        )

        direct = (
            source.join(
                targets,
                source["_source_id"] == targets["_target_id"],
            )
            .select("_code", "_target_id")
        )

        mapped = (
            mapped.select("_code", "_target_id")
            .unionByName(direct)
        )

        lookup = self.unique_mapping(
            mapped, "_code", "_target_id"
        )

        source_lookup = (
            self.unique_mapping(
                source, "_code", "_source_id"
            )
            .withColumnRenamed("_resolved", "_source_concept")
        )

        result = (
            df.withColumn(
                "_code",
                self.icd_key(
                    F.col("condition_source_value")
                ),
            )
            .join(lookup, "_code", "left")
            .join(source_lookup, "_code", "left")
            .withColumn(
                "condition_source_concept_id",
                F.coalesce(
                    F.col("_source_concept"),
                    F.lit(0),
                ).cast("int"),
            )
        )

        # Validate existing explicit IDs.
        # Local placeholder IDs will become zero.
        result = self.validate_ids(
            result, "condition_concept_id", "Condition"
        )

        return (
            result.withColumn(
                "condition_concept_id",
                F.when(
                    F.col("condition_concept_id") > 0,
                    F.col("condition_concept_id"),
                )
                .otherwise(
                    F.coalesce(
                        F.col("_resolved"),
                        F.lit(0),
                    )
                ).cast("int"),
            )
            .drop(
                "_code",
                "_resolved",
                "_source_concept",
            )
        )

    def resolve_measurement(self, df):

        # Resolve only measurements with sufficiently
        # specific semantics in the existing catalog.
        definitions = {
            "8867-4": "Heart rate",
            "8480-6": "Systolic BP",
            "8462-4": "Diastolic BP",
        }
        labels = F.create_map(*[
            F.lit(value) for pair in definitions.items() for value in pair
        ])

        loinc = (
            self.standard
            .filter(
                (F.col("vocabulary_id") == "LOINC")
                & (F.col("domain_id") == "Measurement")
                & F.col("concept_code").isin(*definitions)
            )
            .select(
                F.element_at(labels, F.col("concept_code")).alias("_label"),
                F.col("concept_id").alias("_id"),
            )
        )

        lookup = self.unique_mapping(
            loinc, "_label", "_id"
        )

        result = (
            df.join(
                F.broadcast(lookup),
                df["measurement_source_value"]
                == lookup["_label"],
                "left",
            )
            .withColumn(
                "measurement_concept_id",
                F.coalesce(
                    F.col("_resolved"),
                    F.lit(0),
                ).cast("int"),
            )
            .drop("_label", "_resolved")
        )

        units = (
            self.standard
            .filter(
                (F.col("vocabulary_id") == "UCUM")
                & (F.col("domain_id") == "Unit")
            )
            .select(
                F.col("concept_code").alias("_unit"),
                F.col("concept_id").alias("_id"),
            )
        )

        unit_lookup = self.unique_mapping(
            units, "_unit", "_id"
        )

        unit = F.trim(F.col("unit_source_value"))

        canonical = (
            F.when(
                unit.isin("bpm", "beats/min"), "/min"
            )
            .when(unit == "mmHg", "mm[Hg]")
            .when(
                unit.isin("µmol/L", "μmol/L"), "umol/L"
            )
            .otherwise(unit)
        )

        return (
            result.withColumn("_unit", canonical)
            .join(
                F.broadcast(unit_lookup),
                "_unit",
                "left",
            )
            .withColumn(
                "unit_concept_id",
                F.coalesce(
                    F.col("_resolved"),
                    F.lit(0),
                ).cast("int"),
            )
            .drop("_unit", "_resolved")
        )

    def resolve_drug(self, df):

        # Source vocabulary is not specified by the
        # current MappingSpec. Do not guess drug codes.
        return self.validate_ids(
            df, "drug_concept_id", "Drug"
        )

    def resolve(self, table, df):

        handlers = {
            "person": self.resolve_person,
            "condition_occurrence": self.resolve_condition,
            "measurement": self.resolve_measurement,
            "drug_exposure": self.resolve_drug,
        }

        return handlers[table](df).select(*df.columns)
