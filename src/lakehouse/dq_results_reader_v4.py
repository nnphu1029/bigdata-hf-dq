"""Read verified, published Data Quality results."""

import json

from lakehouse.dq_publication_v4 import read_published
from lakehouse.validation_contract_v4 import canonical_bytes


class DQResultsReader:

    def __init__(self, s3, **identity):
        self._manifest = read_published(
            s3,
            **identity,
        )

    @property
    def manifest(self):
        return json.loads(
            canonical_bytes(self._manifest)
        )

    @property
    def summary(self):
        return self.manifest["summary"]

    @property
    def artifacts(self):
        return tuple(
            self._manifest["artifacts"]
        )

    def open_artifact(self, spark, name):
        if name not in self._manifest["artifacts"]:
            raise ValueError(
                f"Unknown DQ artifact: {name}"
            )

        artifact = self._manifest["artifacts"][name]

        return (
            spark.read.format("delta")
            .option(
                "versionAsOf",
                artifact["version"],
            )
            .load(artifact["path"])
        )

    def open_issues(self, spark):
        return self.open_artifact(
            spark, "issues_detail"
        )

    def open_groups(self, spark):
        return self.open_artifact(
            spark, "issue_groups"
        )

    def open_table_metrics(self, spark):
        return self.open_artifact(
            spark, "table_metrics"
        )
