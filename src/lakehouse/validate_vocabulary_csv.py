"""Strict streaming validation of Athena vocabulary CSV files."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import time
import zipfile
from pathlib import Path

from .vocabulary_schema import SCHEMAS


def require(condition, message):
    if not condition:
        raise ValueError(message)


class HashingReader(io.RawIOBase):
    def __init__(self, source):
        super().__init__()
        self.source = source
        self.digest = hashlib.sha256()
        self.size = 0

    def readable(self):
        return True

    def readinto(self, buffer):
        count = self.source.readinto(buffer)

        if count:
            self.digest.update(
                memoryview(buffer)[:count]
            )
            self.size += count

        return count


def validate_table(archive, table, manifest):
    started = time.monotonic()

    name = f"{table}.csv"

    expected_columns = [
        column[0]
        for column in SCHEMAS[table]
    ]

    expected_rows = manifest["tables"][
        table
    ]["row_count"]

    matches = [
        receipt
        for receipt in manifest["raw_artifacts"].values()
        if receipt["key"].endswith(f"/tables/{name}")
    ]

    require(
        len(matches) == 1,
        f"Missing or ambiguous receipt: {name}",
    )

    receipt = matches[0]

    rows = 0
    invalid_width = 0
    examples = []

    with archive.open(name) as source:
        hashed = HashingReader(source)

        with io.TextIOWrapper(
            io.BufferedReader(
                hashed,
                buffer_size=1024 * 1024,
            ),
            encoding="utf-8-sig",
            errors="strict",
            newline="",
        ) as text:

            reader = csv.reader(
                text,
                delimiter="\t",
                quoting=csv.QUOTE_NONE,
                strict=True,
            )

            header = next(reader, None)

            require(
                header == expected_columns,
                f"Header mismatch: {table}",
            )

            for row in reader:
                rows += 1

                if len(row) != len(expected_columns):
                    invalid_width += 1

                    if len(examples) < 10:
                        examples.append({
                            "record": rows,
                            "physical_line": reader.line_num,
                            "actual_columns": len(row),
                            "expected_columns":
                                len(expected_columns),
                        })

    checks = {
        "row_count_matches":
            rows == expected_rows,

        "column_width_valid":
            invalid_width == 0,

        "sha256_matches":
            hashed.digest.hexdigest()
            == receipt["sha256"],

        "size_matches":
            hashed.size == receipt["size_bytes"],
    }

    return {
        "table": table,
        "status": (
            "PASS"
            if all(checks.values())
            else "FAIL"
        ),
        "actual_rows": rows,
        "expected_rows": expected_rows,
        "invalid_width_rows": invalid_width,
        "invalid_width_examples": examples,
        "sha256": hashed.digest.hexdigest(),
        "size_bytes": hashed.size,
        "checks": checks,
        "elapsed_seconds": round(
            time.monotonic() - started, 2
        ),
    }


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--archive", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--output", required=True)

    args = parser.parse_args()

    manifest = json.loads(
        Path(args.manifest).read_bytes()
    )

    require(
        manifest["status"]
        == "VOCABULARY_MANIFEST_CANDIDATE",
        "Invalid manifest status",
    )

    require(
        set(manifest["tables"]) == set(SCHEMAS),
        "Unexpected table set",
    )

    require(
        manifest["publication_ready"] is False,
        "Unexpected publication state",
    )

    unsigned = dict(manifest)
    expected_hash = unsigned.pop("manifest_sha256")

    from .vocabulary_contract import canonical_bytes

    require(
        hashlib.sha256(
            canonical_bytes(unsigned)
        ).hexdigest() == expected_hash,
        "Manifest checksum mismatch",
    )

    csv.field_size_limit(16 * 1024 * 1024)

    results = []

    with zipfile.ZipFile(args.archive) as archive:
        names = archive.namelist()

        for table in sorted(SCHEMAS):
            require(
                names.count(f"{table}.csv") == 1,
                f"Missing or duplicate CSV: {table}",
            )

            print(
                f"\n===== VALIDATING CSV {table} =====",
                flush=True,
            )

            result = validate_table(
                archive, table, manifest
            )

            results.append(result)

            print(
                json.dumps(result, indent=2),
                flush=True,
            )

    failed = [
        item["table"]
        for item in results
        if item["status"] != "PASS"
    ]

    summary = {
        "schema_version": 1,
        "status": (
            "VOCABULARY_CSV_VERIFIED"
            if not failed
            else "VOCABULARY_CSV_FAILED"
        ),
        "version_id": manifest["version_id"],
        "attempt_id": manifest["attempt_id"],
        "manifest_sha256": expected_hash,
        "tables_checked": len(results),
        "total_rows": sum(
            item["actual_rows"]
            for item in results
        ),
        "invalid_width_rows": sum(
            item["invalid_width_rows"]
            for item in results
        ),
        "failed_tables": failed,
        "tables": results,
        "publication_ready": False,
    }

    summary["report_sha256"] = hashlib.sha256(
        canonical_bytes(summary)
    ).hexdigest()

    with Path(args.output).open("xb") as stream:
        stream.write(canonical_bytes(summary))

    print(
        "\n===== STRICT CSV VALIDATION SUMMARY =====",
        flush=True,
    )

    print(
        json.dumps(summary, indent=2),
        flush=True,
    )

    require(
        not failed,
        "Strict CSV validation failed",
    )

    print(
        "[PASS] Strict CSV validation completed",
        flush=True,
    )


if __name__ == "__main__":
    main()
