"""Discover reusable validated harmonization snapshots."""

import re

from botocore.exceptions import ClientError

from lakehouse.bronze_reader import get_s3_client
from lakehouse.silver_publication_v4 import build_manifest


MAX_REPORTS = 100


class ResumeDiscoveryError(RuntimeError):
    pass


def find_reusable_snapshot(
    source,
    batch_id,
    approval_id,
    allow_partial,
):
    prefix = (
        "harmonization_validation_v4/"
        f"source={source}/"
        f"batch_id={batch_id}/"
        f"approval_id={approval_id}/"
    )

    pattern = re.compile(
        re.escape(prefix)
        + r"attempt_id=([a-f0-9]{32})/"
        + r"([a-f0-9]{64})/validation_report\.json"
    )

    s3 = get_s3_client()

    try:
        candidates = []

        paginator = s3.get_paginator("list_objects_v2")

        for page in paginator.paginate(
            Bucket="silver",
            Prefix=prefix,
            PaginationConfig={"PageSize": 100},
        ):
            for item in page.get("Contents", []):
                match = pattern.fullmatch(item["Key"])

                if match:
                    candidates.append((
                        item["LastModified"],
                        match.group(1),
                        match.group(2),
                    ))

                    if len(candidates) > MAX_REPORTS:
                        raise ResumeDiscoveryError(
                            "Too many validation reports"
                        )

        candidates.sort(reverse=True)

        for _, attempt_id, report_sha in candidates:
            try:
                manifest = build_manifest(
                    s3,
                    source,
                    batch_id,
                    approval_id,
                    attempt_id,
                    report_sha,
                    allow_partial,
                )

                return {
                    "attempt_id": attempt_id,
                    "report_sha": report_sha,
                    "partial": manifest["partial"],
                    "record_quarantine_count":
                        manifest["record_quarantine_count"],
                }

            except ClientError as exc:
                if exc.response["Error"]["Code"] not in (
                    "404", "NoSuchKey", "NotFound"
                ):
                    raise

            except (ValueError, RuntimeError, KeyError, TypeError) as exc:
                if str(exc) in (
                    "Partial publication not authorized",
                    "Execution plan not permitted",
                ):
                    raise ResumeDiscoveryError(
                        "Existing snapshot requires a compatible publication policy"
                    ) from None

                # Invalid metadata must not be silently reused.
                continue

        if candidates:
            raise ResumeDiscoveryError(
                "Existing validation reports could not be verified"
            )

        return None

    finally:
        s3.close()
