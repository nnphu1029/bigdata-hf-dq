"""Publish statistical review catalog metadata."""

import argparse
import json
import re

from lakehouse.bronze_reader import get_s3_client
from lakehouse.correction_storage_v4 import read_json_rows
from lakehouse.silver_publication_v4 import write_once


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    args = parser.parse_args()

    with open(args.plan, encoding="utf-8") as handle:
        plan = json.load(handle)

    prefix = plan["statistical_output_prefix"]

    s3 = get_s3_client()

    try:

        for relative in (
            "index/_SUCCESS",
            "receipt/_SUCCESS",
            "catalog/_delta_log/00000000000000000000.json",
        ):

            s3.head_object(
                Bucket="silver",
                Key=prefix + "/" + relative,
            )

        rows = read_json_rows(
            s3, prefix + "/receipt/"
        )

        require(
            len(rows) == 1,
            "Invalid catalog receipt",
        )

        receipt = rows[0]

        require(
            receipt["catalog_id"] == plan["catalog_id"]
            and receipt["dq_manifest_sha256"]
            == plan["correction"]["dq_manifest_sha256"],
            "Catalog identity mismatch",
        )

        require(
            receipt["iqr_findings"]
            + receipt["if_findings"]
            == receipt["reviewable_findings"],
            "Catalog count mismatch",
        )

        require(
            receipt["cdm_mutations"] == 0
            and receipt["verified_valid"] == 0,
            "Unexpected clinical decisions or mutations",
        )

        inventory = {}

        for page in s3.get_paginator(
            "list_objects_v2"
        ).paginate(
            Bucket="silver",
            Prefix=prefix + "/index/",
        ):

            for item in page.get("Contents", []):

                key = item["Key"]

                relative = key.removeprefix(
                    prefix + "/index/"
                )

                match = re.fullmatch(
                    r"shard=([a-f0-9])/part-[^/]+\.json",
                    relative,
                )

                if not match:
                    continue

                shard = match.group(1)

                head = s3.head_object(
                    Bucket="silver",
                    Key=key,
                )

                inventory.setdefault(
                    shard, []
                ).append({
                    "key": key,
                    "etag": head["ETag"],
                    "size": head["ContentLength"],
                    "version_id": head.get("VersionId"),
                })

        require(
            inventory or receipt["reviewable_findings"] == 0,
            "Review index missing",
        )

        for files in inventory.values():
            files.sort(key=lambda item: item["key"])

        log = s3.head_object(
            Bucket="silver",
            Key=prefix
            + "/catalog/_delta_log/"
            + "00000000000000000000.json",
        )

        write_once(
            s3,
            prefix + "/manifest.json",
            {
                "schema_version": 1,
                "status": "REVIEW_CATALOG_PREPARED",
                "catalog_id": plan["catalog_id"],
                "identity": plan["identity"],
                "dq_manifest_sha256":
                    receipt["dq_manifest_sha256"],
                "artifact": {
                    "path":
                        "s3a://silver/" + prefix + "/catalog",
                    "version": 0,
                    "delta_log_etag": log["ETag"],
                },
                "index": inventory,
                "summary": receipt,
            },
        )

        print("[PASS] Statistical catalog publication")
        print("OUTPUT: s3a://silver/" + prefix + "/manifest.json")
        print("RESULT: PASS")

    finally:
        s3.close()


if __name__ == "__main__":
    main()
