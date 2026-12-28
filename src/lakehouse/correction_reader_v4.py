"""Read-only input boundary for B4 correction proposals."""

import json

from lakehouse.correction_input_resolver_v4 import (
    resolve_inputs,
)
from lakehouse.validation_contract_v4 import canonical_bytes, digest


class CorrectionReader:

    def __init__(
        self, s3, *, source, batch_id, approval_id,
        attempt_id, dq_run_id, allow_partial=False
    ):
        if type(allow_partial) is not bool:
            raise ValueError("allow_partial must be boolean")

        identity = dict(
            source=source,
            batch_id=batch_id,
            approval_id=approval_id,
            attempt_id=attempt_id,
            dq_run_id=dq_run_id,
        )

        silver, dq, predecessor = resolve_inputs(
            s3,
            **identity,
            allow_partial=allow_partial,
        )

        self._tables = tuple(silver["tables"])

        if dq["status"] != "PUBLISHED":
            raise ValueError("DQ run must be published")

        for key, value in identity.items():
            if dq[key] != value or silver[key] != value:
                raise ValueError(
                    f"Correction input identity mismatch: {key}"
                )

        for key in (
            "publication_sha256",
            "partial",
            "record_quarantine_count",
            "output_prefix",
        ):
            if dq[key] != silver[key]:
                raise ValueError(
                    f"Correction input mismatch: {key}"
                )

        if dq["input_counts"] != silver["tables"]:
            raise ValueError("Silver table counts mismatch")

        if silver["partial"] and not allow_partial:
            raise ValueError("Partial Silver not authorized")

        for table in self._tables:
            if f"_{table}_lineage" not in silver["artifacts"]:
                raise ValueError(f"Missing lineage: {table}")

        for name in ("issues_detail", "issue_groups"):
            if name not in dq["artifacts"]:
                raise ValueError(f"Missing DQ artifact: {name}")

        self._contract = {
            "schema_version": 1,
            **identity,
            "silver_publication_sha256":
                silver["publication_sha256"],
            "dq_manifest_sha256": digest(dq),
            "partial": silver["partial"],
            "record_quarantine_count":
                silver["record_quarantine_count"],
            "tables": silver["tables"],
            "silver_artifacts": silver["artifacts"],
            "dq_artifacts": dq["artifacts"],
        }

        if predecessor is not None:
            self._contract["predecessor_execution_id"] = predecessor

    @property
    def contract(self):
        return json.loads(
            canonical_bytes(self._contract)
        )

    def _open(self, spark, artifact):

        return (
            spark.read.format("delta")
            .option("versionAsOf", artifact["version"])
            .load(artifact["path"])
        )

    def open_issues(self, spark):

        return self._open(
            spark, self._contract["dq_artifacts"]["issues_detail"]
        )

    def open_groups(self, spark):

        return self._open(
            spark, self._contract["dq_artifacts"]["issue_groups"]
        )

    def open_table(self, spark, table):

        if table not in self._tables:
            raise ValueError("Unavailable OMOP table")

        return self._open(
            spark, self._contract["silver_artifacts"][table]
        )

    def open_lineage(self, spark, table):
        if table not in self._tables:
            raise ValueError(
                f"Unavailable OMOP table: {table}"
            )

        artifact = self._contract[
            "silver_artifacts"
        ][f"_{table}_lineage"]

        return (
            spark.read.format("delta")
            .option("versionAsOf", artifact["version"])
            .load(artifact["path"])
        )
