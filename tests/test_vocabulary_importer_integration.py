"""Opt-in integration tests against the reference bucket."""

import copy
import os
import uuid

from unittest.mock import patch
from zipfile import ZipFile

import pytest
from botocore.exceptions import ClientError

from lakehouse.bronze_reader import get_s3_client
from lakehouse import import_vocabulary as importer
from lakehouse import vocabulary_reader as reader
from lakehouse import vocabulary_manifest as vm


pytestmark = pytest.mark.skipif(
    os.environ.get("MEDHARMONIQ_VOCAB_INTEGRATION") != "1",
    reason="Requires explicit Silo integration opt-in",
)


@pytest.fixture(scope="module")
def s3():
    client = get_s3_client()

    try:
        yield client
    finally:
        client.close()


def make_archive(path):
    with ZipFile(path, "w") as archive:
        for table, columns in vm.TABLE_SCHEMAS.items():
            lines = ["\t".join(columns)]

            if table == "VOCABULARY":
                for index, vid in enumerate(
                    sorted(vm.REQUIRED_VOCABULARIES), 1
                ):
                    lines.append(
                        f"{vid}\tTest\tTest\t1\t{index}"
                    )

            archive.writestr(
                f"{table}.csv",
                "\n".join(lines) + "\n",
            )

        archive.writestr(
            "TEST_METADATA.csv",
            uuid.uuid4().hex + "\n",
        )

    return path


@pytest.fixture(scope="module")
def imported(s3, tmp_path_factory):
    root = tmp_path_factory.mktemp("vocabulary-import")
    archive = make_archive(root / "synthetic.zip")
    work = root / "work"

    result = importer.import_archive(
        s3, archive, work
    )

    verified = reader.read_verified_raw(
        s3, result["version_id"]
    )

    return {
        "archive": archive,
        "work": work,
        "result": result,
        "verified": verified,
        "version": result["version_id"],
    }


def test_tc01_import(imported):
    result = imported["result"]

    assert result["status"] == "RAW_IMPORTED"
    assert result["artifact_count"] == 7
    assert result["table_count"] == 6
    assert not result["publication_ready"]


def test_tc02_reader(imported):
    verified = imported["verified"]

    assert verified["status"] == "RAW_VERIFIED"
    assert verified["artifact_count"] == 7
    assert verified["table_count"] == 6


def test_tc03_idempotent_import(s3, imported):
    result = importer.import_archive(
        s3,
        imported["archive"],
        imported["work"],
    )

    assert result == imported["result"]

    verified = reader.read_verified_raw(
        s3, imported["version"]
    )

    assert (
        verified["manifest"]["artifacts"]
        == imported["verified"]["manifest"]["artifacts"]
    )


def test_tc04_full_scan(s3, imported):
    result = reader.read_verified_raw(
        s3,
        imported["version"],
        full_scan=True,
    )

    assert result["full_scan_completed"] is True


def test_tc05_unknown_version(s3):
    version = uuid.uuid4().hex * 2

    with pytest.raises(ClientError) as exc:
        reader.read_verified_raw(s3, version)

    assert (
        exc.value.response["ResponseMetadata"]
        ["HTTPStatusCode"] == 404
    )


@pytest.mark.parametrize(
    "case,expected",
    [
        ("TC06", "Incomplete raw artifact set"),
        ("TC07", "Source manifest SHA256 mismatch"),
        ("TC08", "Artifact size mismatch"),
        ("TC09", "Artifact identity mismatch"),
        ("TC10", "Receipt location mismatch"),
        ("TC11", "Raw summary mismatch"),
    ],
)
def test_invalid_metadata(
    s3, imported, case, expected
):
    manifest = copy.deepcopy(
        imported["verified"]["manifest"]
    )

    artifacts = manifest["artifacts"]

    if case == "TC06":
        artifacts.pop("CONCEPT.csv")

    elif case == "TC07":
        manifest["source_manifest"][
            "manifest_sha256"
        ] = "0" * 64

    elif case == "TC08":
        artifacts["CONCEPT.csv"]["size_bytes"] += 1

    elif case == "TC09":
        artifacts["CONCEPT.csv"][
            "version_id"
        ] = "invalid-version"

    elif case == "TC10":
        artifacts["CONCEPT.csv"]["key"] = (
            "unauthorized/path.csv"
        )

    elif case == "TC11":
        manifest["summary"]["total_stored_bytes"] += 1

    original = reader.read_metadata

    def modified_metadata(client, key, expected=None):
        value, receipt = original(
            client, key, expected
        )

        if key.endswith("/manifest.json"):
            return manifest, receipt

        return value, receipt

    with patch.object(
        reader,
        "read_metadata",
        side_effect=modified_metadata,
    ):
        with pytest.raises(
            ValueError, match=expected
        ):
            reader.read_verified_raw(
                s3, imported["version"]
            )


@pytest.fixture(scope="module")
def interrupted(s3, tmp_path_factory):
    root = tmp_path_factory.mktemp(
        "vocabulary-recovery"
    )

    archive = make_archive(root / "recovery.zip")
    work = root / "work"

    version = vm.sha256_file(archive)
    prefix = f"{vm.PREFIX}/raw/version={version}"

    original = importer.store_file

    def interrupted_store(client, path, key, **kwargs):
        if key.endswith("/CONCEPT_RELATIONSHIP.csv"):
            raise RuntimeError("Simulated interruption")

        return original(
            client, path, key, **kwargs
        )

    with patch.object(
        importer,
        "store_file",
        side_effect=interrupted_store,
    ):
        with pytest.raises(
            RuntimeError,
            match="Simulated interruption",
        ):
            importer.import_archive(
                s3, archive, work
            )

    with pytest.raises(ClientError) as exc:
        s3.head_object(
            Bucket=vm.BUCKET,
            Key=f"{prefix}/_SUCCESS",
        )

    assert (
        exc.value.response["ResponseMetadata"]
        ["HTTPStatusCode"] == 404
    )

    original_head = s3.head_object(
        Bucket=vm.BUCKET,
        Key=f"{prefix}/vocabulary.zip",
    )

    return {
        "archive": archive,
        "work": work,
        "version": version,
        "original_version": original_head["VersionId"],
    }


def test_tc12_interrupted_import(interrupted):
    assert interrupted["original_version"]


def test_tc13_recovery(s3, interrupted):
    result = importer.import_archive(
        s3,
        interrupted["archive"],
        interrupted["work"],
    )

    assert result["status"] == "RAW_IMPORTED"

    verified = reader.read_verified_raw(
        s3,
        interrupted["version"],
        full_scan=True,
    )

    receipt = verified["manifest"]["artifacts"][
        "vocabulary.zip"
    ]

    assert (
        receipt["version_id"]
        == interrupted["original_version"]
    )

    assert verified["artifact_count"] == 7
    assert verified["full_scan_completed"]
