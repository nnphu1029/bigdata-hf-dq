import hashlib
import stat
import warnings
from zipfile import ZipFile, ZipInfo, ZIP_STORED

import pytest

from lakehouse import vocabulary_manifest as vm


def inventory_text(ids=None):
    if ids is None:
        ids = sorted(vm.REQUIRED_VOCABULARIES)

    header = "\t".join(
        vm.TABLE_SCHEMAS["VOCABULARY"]
    )

    rows = [
        f"{vid}\t{vid} name\tOMOP\tTest version\t{i}"
        for i, vid in enumerate(ids, 1)
    ]

    return "\n".join([header, *rows]) + "\n"


def make_archive(
    tmp_path,
    *,
    overrides=None,
    omit=(),
    extras=(),
    name="vocabulary.zip",
):
    path = tmp_path / name
    overrides = overrides or {}

    with ZipFile(path, "w", ZIP_STORED) as archive:
        for table, columns in vm.TABLE_SCHEMAS.items():
            filename = f"{table}.csv"

            if filename in omit:
                continue

            if table == "VOCABULARY":
                content = inventory_text()
            else:
                content = "\t".join(columns) + "\n"

            archive.writestr(
                filename,
                overrides.get(filename, content),
            )

        for filename, content in extras:
            archive.writestr(filename, content)

    return path


def test_valid_manifest(tmp_path):
    path = make_archive(tmp_path)
    result = vm.build_manifest(path)

    assert result["status"] == "SOURCE_INSPECTED"
    assert result["bucket"] == "reference"
    assert result["schema_version"] == 1
    assert result["source"]["crc_verified"] is True
    assert result["summary"]["selected_tables"] == 6
    assert result["summary"]["archive_members"] == 6
    assert not result["publication_ready"]


def test_archive_sha256(tmp_path):
    path = make_archive(tmp_path)
    expected = hashlib.sha256(path.read_bytes()).hexdigest()

    result = vm.build_manifest(path)

    assert result["version_id"] == expected
    assert result["source"]["sha256"] == expected


def test_manifest_sha256(tmp_path):
    path = make_archive(tmp_path)
    result = vm.build_manifest(path)

    actual = result.pop("manifest_sha256")

    expected = hashlib.sha256(
        vm.canonical_bytes(result)
    ).hexdigest()

    assert actual == expected


def test_deterministic_manifest(tmp_path):
    path = make_archive(tmp_path)

    assert (
        vm.build_manifest(path)
        == vm.build_manifest(path)
    )


def test_manifest_independent_of_filename(tmp_path):
    path = make_archive(tmp_path)
    renamed = tmp_path / "renamed.zip"
    renamed.write_bytes(path.read_bytes())

    assert (
        vm.build_manifest(path)
        == vm.build_manifest(renamed)
    )


def test_selected_object_keys(tmp_path):
    result = vm.build_manifest(make_archive(tmp_path))
    version = result["version_id"]

    prefix = f"omop/vocabulary/raw/version={version}"

    assert result["source"]["object_key"] == (
        f"{prefix}/vocabulary.zip"
    )

    for name, entry in result["files"].items():
        assert entry["selected"]
        assert entry["object_key"] == (
            f"{prefix}/tables/{name}"
        )


def test_optional_table_preserved(tmp_path):
    path = make_archive(
        tmp_path,
        extras=[
            ("CONCEPT_ANCESTOR.csv", "ancestor\n")
        ],
    )

    result = vm.build_manifest(path)
    entry = result["files"]["CONCEPT_ANCESTOR.csv"]

    assert entry["selected"] is False
    assert "object_key" not in entry
    assert result["summary"]["archive_members"] == 7
    assert result["summary"]["selected_tables"] == 6


def test_size_reconciliation(tmp_path):
    path = make_archive(
        tmp_path,
        extras=[("OPTIONAL.csv", "optional\n")],
    )

    result = vm.build_manifest(path)

    total = sum(
        entry["size_bytes"]
        for entry in result["files"].values()
    )

    selected = sum(
        entry["size_bytes"]
        for entry in result["files"].values()
        if entry["selected"]
    )

    assert result["summary"]["total_uncompressed_bytes"] == total
    assert result["summary"]["selected_uncompressed_bytes"] == selected


@pytest.mark.parametrize("table", vm.TABLE_SCHEMAS)
def test_missing_required_table(tmp_path, table):
    path = make_archive(
        tmp_path,
        omit=[f"{table}.csv"],
    )

    with pytest.raises(ValueError, match="Missing tables"):
        vm.build_manifest(path)


@pytest.mark.parametrize("table", vm.TABLE_SCHEMAS)
def test_invalid_header(tmp_path, table):
    path = make_archive(
        tmp_path,
        overrides={
            f"{table}.csv": "invalid_header\n"
        },
    )

    with pytest.raises(ValueError, match="Invalid schema"):
        vm.build_manifest(path)


def test_wrong_delimiter(tmp_path):
    content = ",".join(vm.TABLE_SCHEMAS["CONCEPT"])

    path = make_archive(
        tmp_path,
        overrides={"CONCEPT.csv": content + "\n"},
    )

    with pytest.raises(ValueError, match="Invalid schema"):
        vm.build_manifest(path)


def test_missing_vocabulary(tmp_path):
    ids = sorted(vm.REQUIRED_VOCABULARIES - {"UCUM"})

    path = make_archive(
        tmp_path,
        overrides={
            "VOCABULARY.csv": inventory_text(ids)
        },
    )

    with pytest.raises(ValueError, match="Missing vocabularies"):
        vm.build_manifest(path)


def test_duplicate_vocabulary(tmp_path):
    ids = sorted(vm.REQUIRED_VOCABULARIES) + ["UCUM"]

    path = make_archive(
        tmp_path,
        overrides={
            "VOCABULARY.csv": inventory_text(ids)
        },
    )

    with pytest.raises(ValueError, match="Duplicate vocabulary"):
        vm.build_manifest(path)


def test_empty_vocabulary_id(tmp_path):
    ids = sorted(vm.REQUIRED_VOCABULARIES) + [""]

    path = make_archive(
        tmp_path,
        overrides={
            "VOCABULARY.csv": inventory_text(ids)
        },
    )

    with pytest.raises(ValueError, match="Empty vocabulary ID"):
        vm.build_manifest(path)


@pytest.mark.parametrize("row", [
    "BROKEN\tmissing_columns\n",
    "BROKEN\tname\tref\tversion\t1\textra\n",
])
def test_malformed_inventory(tmp_path, row):
    path = make_archive(
        tmp_path,
        overrides={
            "VOCABULARY.csv": inventory_text() + row
        },
    )

    with pytest.raises(ValueError, match="Malformed"):
        vm.build_manifest(path)


@pytest.mark.parametrize("filename", [
    "../CONCEPT.csv",
    "/CONCEPT.csv",
    "nested/CONCEPT.csv",
    "nested\\CONCEPT.csv",
    "C:CONCEPT.csv",
    "malicious.exe",
])
def test_unsafe_members(tmp_path, filename):
    path = make_archive(
        tmp_path,
        extras=[(filename, "unsafe")],
    )

    with pytest.raises(ValueError, match="Unsafe"):
        vm.build_manifest(path)


def test_duplicate_zip_member(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)

        path = make_archive(
            tmp_path,
            extras=[("CONCEPT.csv", "duplicate")],
        )

    with pytest.raises(ValueError, match="Duplicate ZIP member"):
        vm.build_manifest(path)


def test_symlink_member(tmp_path):
    path = make_archive(tmp_path)

    info = ZipInfo("LINK.csv")
    info.create_system = 3
    info.external_attr = (stat.S_IFLNK | 0o777) << 16

    with ZipFile(path, "a") as archive:
        archive.writestr(info, "/etc/passwd")

    with pytest.raises(ValueError, match="Unsupported ZIP member"):
        vm.build_manifest(path)


def test_archive_size_boundary(tmp_path, monkeypatch):
    path = make_archive(tmp_path)
    size = path.stat().st_size

    monkeypatch.setattr(vm, "MAX_ARCHIVE_BYTES", size)
    vm.build_manifest(path)

    monkeypatch.setattr(vm, "MAX_ARCHIVE_BYTES", size - 1)

    with pytest.raises(ValueError, match="Invalid archive size"):
        vm.build_manifest(path)


def test_uncompressed_size_boundary(tmp_path, monkeypatch):
    path = make_archive(tmp_path)

    with ZipFile(path) as archive:
        size = sum(x.file_size for x in archive.infolist())

    monkeypatch.setattr(vm, "MAX_UNCOMPRESSED_BYTES", size)
    vm.build_manifest(path)

    monkeypatch.setattr(vm, "MAX_UNCOMPRESSED_BYTES", size - 1)

    with pytest.raises(ValueError, match="uncompressed size"):
        vm.build_manifest(path)


def test_member_count_boundary(tmp_path, monkeypatch):
    path = make_archive(tmp_path)

    monkeypatch.setattr(vm, "MAX_MEMBERS", 6)
    vm.build_manifest(path)

    monkeypatch.setattr(vm, "MAX_MEMBERS", 5)

    with pytest.raises(ValueError, match="member count"):
        vm.build_manifest(path)


def test_inventory_size_limit(tmp_path, monkeypatch):
    path = make_archive(tmp_path)

    monkeypatch.setattr(vm, "MAX_INVENTORY_BYTES", 1)

    with pytest.raises(ValueError, match="inventory exceeds"):
        vm.build_manifest(path)


def test_missing_archive(tmp_path):
    with pytest.raises(ValueError, match="Archive not found"):
        vm.build_manifest(tmp_path / "missing.zip")


def test_empty_archive(tmp_path):
    path = tmp_path / "empty.zip"
    path.touch()

    with pytest.raises(ValueError, match="Invalid archive size"):
        vm.build_manifest(path)


def test_crc_corruption(tmp_path):
    path = make_archive(
        tmp_path,
        extras=[
            ("OPTIONAL.csv", "CRC_TEST_PAYLOAD")
        ],
    )

    payload = path.read_bytes()

    assert payload.count(b"CRC_TEST_PAYLOAD") == 1

    path.write_bytes(
        payload.replace(
            b"CRC_TEST_PAYLOAD",
            b"CRC_BAD_PAYLOAD!",
        )
    )

    with pytest.raises(ValueError, match="CRC verification failed"):
        vm.build_manifest(path)


def test_crc_skip_is_explicit(tmp_path):
    path = make_archive(tmp_path)

    result = vm.build_manifest(
        path,
        verify_crc=False,
    )

    assert result["source"]["crc_verified"] is False
    assert result["publication_ready"] is False


def test_source_modified_during_inspection(tmp_path, monkeypatch):
    path = make_archive(tmp_path)
    original = vm.read_inventory

    def modify_source(archive):
        result = original(archive)

        with path.open("ab") as stream:
            stream.write(b"modified")

        return result

    monkeypatch.setattr(
        vm,
        "read_inventory",
        modify_source,
    )

    with pytest.raises(ValueError, match="Source archive changed"):
        vm.build_manifest(path)
