"""Verified Silver input for the Data Quality pipeline."""

import hashlib
import re

from lakehouse.silver_publication_v4 import (
    read_published,
    open_published_table,
    identity_prefix,
)
from lakehouse.validation_contract_v4 import canonical_bytes


OMOP_TABLES = (
    "person",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
)


class DQReader:

    def __init__(
        self,
        s3,
        source,
        batch_id,
        approval_id,
        attempt_id,
        dq_run_id,
        *,
        allow_partial=False,
    ):
        if not re.fullmatch(r"[a-f0-9]{32}", dq_run_id):
            raise ValueError("Invalid DQ run ID")

        prefix = identity_prefix(
            source, batch_id, approval_id, attempt_id
        )

        self._manifest = read_published(
            s3,
            source,
            batch_id,
            approval_id,
            attempt_id,
            allow_partial=allow_partial,
        )

        self._tables = tuple(
            name for name in OMOP_TABLES
            if name in self._manifest["tables"]
        )

        self._contract = {
            "schema_version": 1,
            "source": source,
            "batch_id": batch_id,
            "approval_id": approval_id,
            "attempt_id": attempt_id,
            "dq_run_id": dq_run_id,
            "publication_sha256": hashlib.sha256(
                canonical_bytes(self._manifest)
            ).hexdigest(),
            "partial": self._manifest["partial"],
            "record_quarantine_count":
                self._manifest["record_quarantine_count"],
            "tables": self._manifest["tables"],
            "missing_tables": [
                name for name in OMOP_TABLES
                if name not in self._tables
            ],
            "artifacts": self._manifest["artifacts"],
            "output_prefix": (
                f"dq_v1/{prefix}/dq_run_id={dq_run_id}"
            ),
        }

    @property
    def contract(self):
        # Return an independent JSON-compatible snapshot.
        import json
        return json.loads(canonical_bytes(self._contract))

    @property
    def tables(self):
        return self._tables

    @property
    def output_uri(self):
        return "s3a://silver/" + self._contract["output_prefix"]

    def open_table(self, spark, name):
        if name not in self._tables:
            raise ValueError(f"Unavailable OMOP table: {name}")

        return open_published_table(
            spark, self._manifest, name
        )

    def open_tables(self, spark):
        return {
            name: self.open_table(spark, name)
            for name in self._tables
        }
