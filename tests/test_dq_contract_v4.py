"""Regression tests for Data Quality V4 contracts."""

from copy import deepcopy
from unittest.mock import MagicMock

import pytest

from lakehouse import dq_reader
from lakehouse import dq_publication_v4 as publication
from lakehouse import dq_results_reader_v4 as results
from lakehouse.validation_contract_v4 import digest


IDENTITY = {
    "source": "vn_hospital",
    "batch_id": "a" * 32,
    "approval_id": "b" * 32,
    "attempt_id": "c" * 32,
    "dq_run_id": "d" * 32,
    "allow_partial": True,
}


@pytest.fixture
def silver_manifest():
    tables = {
        "person": 334,
        "condition_occurrence": 1010,
        "measurement": 8070,
        "drug_exposure": 688,
    }

    return {
        "status": "PUBLISHED",
        "partial": True,
        "record_quarantine_count": 322,
        "tables": tables,
        "artifacts": {
            name: {
                "path": f"s3a://silver/test/{name}",
                "version": 0,
            }
            for name in tables
        },
    }


@pytest.fixture
def reader(monkeypatch, silver_manifest):
    monkeypatch.setattr(
        dq_reader,
        "read_published",
        lambda *a, **kw: deepcopy(silver_manifest),
    )

    return dq_reader.DQReader(
        MagicMock(),
        **IDENTITY,
    )


class TestDQReader:

    def test_contract_identity(self, reader):
        contract = reader.contract

        for key in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
            "dq_run_id",
        ):
            assert contract[key] == IDENTITY[key]

    def test_table_coverage(self, reader):
        assert reader.tables == dq_reader.OMOP_TABLES
        assert reader.contract["missing_tables"] == []
        assert sum(reader.contract["tables"].values()) == 10102

    def test_partial_metadata(self, reader):
        assert reader.contract["partial"] is True
        assert reader.contract["record_quarantine_count"] == 322

    def test_snapshot_digest(self, reader, silver_manifest):
        assert (
            reader.contract["publication_sha256"]
            == digest(silver_manifest)
        )

    def test_contract_mutation_protection(self, reader):
        contract = reader.contract
        contract["tables"]["person"] = 0
        contract["artifacts"]["person"]["version"] = 99

        assert reader.contract["tables"]["person"] == 334
        assert reader.contract["artifacts"]["person"]["version"] == 0

    def test_output_uri(self, reader):
        assert reader.output_uri.startswith("s3a://silver/dq_v1/")
        assert reader.output_uri.endswith("dq_run_id=" + "d" * 32)

    def test_run_isolation(self, reader):
        second = dq_reader.DQReader(
            MagicMock(),
            **{**IDENTITY, "dq_run_id": "e" * 32},
        )

        assert second.output_uri != reader.output_uri

        assert (
            second.contract["publication_sha256"]
            == reader.contract["publication_sha256"]
        )

    @pytest.mark.parametrize(
        "invalid_id",
        ["", "invalid", "../escape", "A" * 32, "a" * 31],
    )
    def test_invalid_run_id(self, invalid_id):
        with pytest.raises(ValueError):
            dq_reader.DQReader(
                MagicMock(),
                **{**IDENTITY, "dq_run_id": invalid_id},
            )

    def test_unknown_table(self, reader):
        with pytest.raises(ValueError):
            reader.open_table(MagicMock(), "unknown")

    def test_partial_policy_forwarding(self, monkeypatch):
        def reject(*args, **kwargs):
            assert kwargs["allow_partial"] is False
            raise RuntimeError("Partial publication denied")

        monkeypatch.setattr(
            dq_reader, "read_published", reject
        )

        with pytest.raises(RuntimeError):
            dq_reader.DQReader(
                MagicMock(),
                **{**IDENTITY, "allow_partial": False},
            )

    def test_missing_table_metadata(
        self, monkeypatch, silver_manifest
    ):
        silver_manifest["tables"].pop("drug_exposure")
        silver_manifest["artifacts"].pop("drug_exposure")

        monkeypatch.setattr(
            dq_reader,
            "read_published",
            lambda *a, **kw: silver_manifest,
        )

        instance = dq_reader.DQReader(
            MagicMock(),
            **IDENTITY,
        )

        assert instance.contract["missing_tables"] == [
            "drug_exposure"
        ]

    def test_open_table_delegation(
        self, reader, monkeypatch
    ):
        opener = MagicMock()

        monkeypatch.setattr(
            dq_reader, "open_published_table", opener
        )

        spark = MagicMock()

        reader.open_table(spark, "measurement")

        args = opener.call_args.args

        assert args[0] is spark
        assert args[2] == "measurement"
        assert args[1]["artifacts"]["measurement"]["version"] == 0


@pytest.fixture
def publication_fixture(monkeypatch, reader):
    contract = reader.contract

    manifest = {
        "status": "PUBLISHED",
        "schema_version": 1,
        "dq_run_id": contract["dq_run_id"],
        "output_prefix": contract["output_prefix"],
        "summary": {
            "total_issues": 475,
            "dq_score_pct": 51.8,
        },
        "artifacts": {
            "issues_detail": {
                "path": reader.output_uri + "/consolidated/issues_detail",
                "version": 0,
            },
        },
    }

    monkeypatch.setattr(
        publication,
        "get_contract",
        lambda *a, **kw: deepcopy(contract),
    )

    monkeypatch.setattr(
        publication,
        "build_manifest",
        lambda *a, **kw: deepcopy(manifest),
    )

    return manifest


class TestDQPublication:

    def test_publish_receipt(
        self, monkeypatch, publication_fixture
    ):
        writer = MagicMock()

        monkeypatch.setattr(
            publication, "write_once", writer
        )

        s3 = MagicMock()

        result = publication.publish(
            s3, **IDENTITY
        )

        assert result["manifest"] == publication_fixture

        assert (
            result["manifest_sha256"]
            == digest(publication_fixture)
        )

        assert result["manifest_key"].endswith(
            "/manifest.json"
        )

        writer.assert_called_once_with(
            s3,
            result["manifest_key"],
            publication_fixture,
        )

    def test_verified_read(
        self, monkeypatch, publication_fixture
    ):
        monkeypatch.setattr(
            publication,
            "read_json",
            lambda *a: deepcopy(publication_fixture),
        )

        assert publication.read_published(
            MagicMock(), **IDENTITY
        ) == publication_fixture

    @pytest.mark.parametrize(
        "field,value",
        [
            ("status", "INCOMPLETE"),
            ("dq_run_id", "f" * 32),
            ("schema_version", 99),
            ("output_prefix", "unexpected"),
        ],
    )
    def test_reject_modified_manifest(
        self, monkeypatch, publication_fixture,
        field, value
    ):
        modified = deepcopy(publication_fixture)
        modified[field] = value

        monkeypatch.setattr(
            publication,
            "read_json",
            lambda *a: modified,
        )

        with pytest.raises(RuntimeError):
            publication.read_published(
                MagicMock(), **IDENTITY
            )

    def test_empty_artifact_rejected(self):
        s3 = MagicMock()
        s3.head_object.return_value = {
            "ContentLength": 0
        }

        with pytest.raises(RuntimeError):
            publication.object_receipt(
                s3, "empty"
            )

    def test_artifact_receipt(self):
        s3 = MagicMock()

        s3.head_object.return_value = {
            "ContentLength": 128,
            "ETag": '"test-etag"',
            "VersionId": "version-1",
        }

        receipt = publication.object_receipt(
            s3, "test"
        )

        assert receipt == {
            "key": "test",
            "etag": '"test-etag"',
            "size_bytes": 128,
            "version_id": "version-1",
        }


class TestDQResultsReader:

    @pytest.fixture
    def instance(
        self, monkeypatch, publication_fixture
    ):
        monkeypatch.setattr(
            results,
            "read_published",
            lambda *a, **kw: deepcopy(publication_fixture),
        )

        return results.DQResultsReader(
            MagicMock(), **IDENTITY
        )

    def test_summary(self, instance):
        assert instance.summary["total_issues"] == 475
        assert instance.summary["dq_score_pct"] == 51.8

    def test_manifest_mutation_protection(self, instance):
        manifest = instance.manifest
        manifest["summary"]["total_issues"] = 0

        assert instance.summary["total_issues"] == 475

    def test_unknown_artifact(self, instance):
        with pytest.raises(ValueError):
            instance.open_artifact(
                MagicMock(), "unknown"
            )

    def test_versioned_delta_read(self, instance):
        spark = MagicMock()

        instance.open_issues(spark)

        spark.read.format.assert_called_once_with(
            "delta"
        )

        formatted = spark.read.format.return_value

        formatted.option.assert_called_once_with(
            "versionAsOf", 0
        )

        formatted.option.return_value.load.assert_called_once_with(
            instance.manifest["artifacts"]["issues_detail"]["path"]
        )
