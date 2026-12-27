"""Source manifest for versioned OMOP vocabulary imports."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import stat
from pathlib import Path
from zipfile import ZipFile


SCHEMA_VERSION = 1
BUCKET = "reference"
PREFIX = "omop/vocabulary"

CHUNK_SIZE = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 8 * 1024**3
MAX_UNCOMPRESSED_BYTES = 32 * 1024**3
MAX_MEMBERS = 64
MAX_INVENTORY_BYTES = 1024 * 1024

TABLE_SCHEMAS = {
    "CONCEPT": (
        "concept_id",
        "concept_name",
        "domain_id",
        "vocabulary_id",
        "concept_class_id",
        "standard_concept",
        "concept_code",
        "valid_start_date",
        "valid_end_date",
        "invalid_reason",
    ),
    "CONCEPT_RELATIONSHIP": (
        "concept_id_1",
        "concept_id_2",
        "relationship_id",
        "valid_start_date",
        "valid_end_date",
        "invalid_reason",
    ),
    "VOCABULARY": (
        "vocabulary_id",
        "vocabulary_name",
        "vocabulary_reference",
        "vocabulary_version",
        "vocabulary_concept_id",
    ),
    "DOMAIN": (
        "domain_id",
        "domain_name",
        "domain_concept_id",
    ),
    "RELATIONSHIP": (
        "relationship_id",
        "relationship_name",
        "is_hierarchical",
        "defines_ancestry",
        "reverse_relationship_id",
        "relationship_concept_id",
    ),
    "CONCEPT_CLASS": (
        "concept_class_id",
        "concept_class_name",
        "concept_class_concept_id",
    ),
}

REQUIRED_VOCABULARIES = frozenset({
    "Gender",
    "Race",
    "Ethnicity",
    "ICD10",
    "SNOMED",
    "LOINC",
    "RxNorm",
    "RxNorm Extension",
    "UCUM",
    "Type Concept",
})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical_bytes(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_file(path):
    digest = hashlib.sha256()

    with Path(path).open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            digest.update(chunk)

    return digest.hexdigest()


def validate_members(archive):
    members = archive.infolist()

    require(
        0 < len(members) <= MAX_MEMBERS,
        "Invalid archive member count",
    )

    seen = set()
    total_size = 0

    for member in members:
        name = member.filename

        require(
            name not in seen,
            f"Duplicate ZIP member: {name}",
        )

        require(
            "/" not in name
            and "\\" not in name
            and ":" not in name
            and name.endswith(".csv")
            and name[:-4].replace("_", "").isalnum(),
            f"Unsafe or unsupported member: {name}",
        )

        mode = member.external_attr >> 16

        require(
            not member.is_dir()
            and not stat.S_ISLNK(mode),
            f"Unsupported ZIP member: {name}",
        )

        require(
            not member.flag_bits & 1,
            f"Encrypted ZIP member: {name}",
        )

        seen.add(name)
        total_size += member.file_size

        require(
            total_size <= MAX_UNCOMPRESSED_BYTES,
            "Archive exceeds uncompressed size limit",
        )

    required = {
        f"{table}.csv"
        for table in TABLE_SCHEMAS
    }

    require(
        required.issubset(seen),
        f"Missing tables: {sorted(required - seen)}",
    )

    return members, total_size


def read_header(archive, table):
    name = f"{table}.csv"

    with archive.open(name) as raw:
        with io.TextIOWrapper(
            raw,
            encoding="utf-8-sig",
            newline="",
        ) as stream:
            reader = csv.reader(
                stream,
                delimiter="\t",
                strict=True,
            )
            header = next(reader, [])

    expected = TABLE_SCHEMAS[table]

    require(
        tuple(header) == expected,
        f"Invalid schema for {table}: {header}",
    )

    return header


def read_inventory(archive):
    name = "VOCABULARY.csv"

    require(
        archive.getinfo(name).file_size
        <= MAX_INVENTORY_BYTES,
        "Vocabulary inventory exceeds size limit",
    )

    inventory = {}

    with archive.open(name) as raw:
        with io.TextIOWrapper(
            raw,
            encoding="utf-8-sig",
            newline="",
        ) as stream:
            reader = csv.DictReader(
                stream,
                delimiter="\t",
                strict=True,
            )

            for row in reader:
                require(
                    None not in row
                    and all(
                        value is not None
                        for value in row.values()
                    ),
                    "Malformed vocabulary inventory row",
                )

                vocabulary_id = row["vocabulary_id"]

                require(
                    bool(vocabulary_id.strip()),
                    "Empty vocabulary ID",
                )

                require(
                    vocabulary_id not in inventory,
                    f"Duplicate vocabulary: {vocabulary_id}",
                )

                inventory[vocabulary_id] = row

    missing = REQUIRED_VOCABULARIES - inventory.keys()

    require(
        not missing,
        f"Missing vocabularies: {sorted(missing)}",
    )

    return inventory


def build_manifest(path, *, verify_crc=True):
    path = Path(path)

    require(
        path.is_file(),
        f"Archive not found: {path}",
    )

    before = path.stat()

    require(
        0 < before.st_size <= MAX_ARCHIVE_BYTES,
        "Invalid archive size",
    )

    archive_sha256 = sha256_file(path)
    version_id = archive_sha256

    raw_prefix = (
        f"{PREFIX}/raw/version={version_id}"
    )

    with ZipFile(path) as archive:
        members, total_size = validate_members(archive)

        if verify_crc:
            corrupted = archive.testzip()

            require(
                corrupted is None,
                f"ZIP CRC verification failed: {corrupted}",
            )

        headers = {
            table: read_header(archive, table)
            for table in TABLE_SCHEMAS
        }

        inventory = read_inventory(archive)

        files = {}

        for member in sorted(
            members,
            key=lambda item: item.filename,
        ):
            table = member.filename[:-4]
            selected = table in TABLE_SCHEMAS

            entry = {
                "size_bytes": member.file_size,
                "compressed_bytes": member.compress_size,
                "crc32": f"{member.CRC:08x}",
                "selected": selected,
            }

            if selected:
                entry["columns"] = headers[table]
                entry["object_key"] = (
                    f"{raw_prefix}/tables/{member.filename}"
                )

            files[member.filename] = entry

    after = path.stat()

    require(
        (
            before.st_dev,
            before.st_ino,
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
        )
        ==
        (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
        ),
        "Source archive changed during inspection",
    )

    selected_bytes = sum(
        entry["size_bytes"]
        for entry in files.values()
        if entry["selected"]
    )

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "status": "SOURCE_INSPECTED",
        "version_id": version_id,
        "bucket": BUCKET,
        "source": {
            "format": "ATHENA_ZIP",
            "sha256": archive_sha256,
            "size_bytes": before.st_size,
            "object_key": f"{raw_prefix}/vocabulary.zip",
            "crc_verified": verify_crc,
        },
        "summary": {
            "archive_members": len(files),
            "selected_tables": len(TABLE_SCHEMAS),
            "total_uncompressed_bytes": total_size,
            "selected_uncompressed_bytes": selected_bytes,
            "vocabulary_count": len(inventory),
        },
        "vocabularies": inventory,
        "files": files,
        "publication_ready": False,
    }

    manifest["manifest_sha256"] = hashlib.sha256(
        canonical_bytes(manifest)
    ).hexdigest()

    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", required=True)
    args = parser.parse_args()

    manifest = build_manifest(args.archive)

    print(json.dumps(
        manifest,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    ))


if __name__ == "__main__":
    main()
