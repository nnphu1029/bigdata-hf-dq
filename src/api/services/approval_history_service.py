"""Recover committed mapping approvals from durable storage."""

import re

from lakehouse.approval_reader import read_published_approval
from lakehouse.mapping_storage import validate_source, validate_id


def list_approvals(s3, source, batch_id):
    validate_source(source)
    validate_id(batch_id, "batch ID")

    prefix = (
        f"mapping_approvals/source={source}/"
        f"batch_id={batch_id}/"
    )

    pattern = re.compile(
        re.escape(prefix) + r"approval_id=([a-f0-9]{32})/_SUCCESS"
    )

    paginator = s3.get_paginator("list_objects_v2")
    candidates = []

    for page in paginator.paginate(
        Bucket="silver",
        Prefix=prefix,
    ):
        for item in page.get("Contents", []):
            match = pattern.fullmatch(item["Key"])

            if match:
                candidates.append((
                    item["LastModified"],
                    match.group(1),
                ))

    candidates.sort(reverse=True)

    approvals = []

    for _, approval_id in candidates:
        result = read_published_approval(
            s3, source, batch_id, approval_id
        )

        index = result["index"]

        approvals.append({
            "source": source,
            "batch_id": batch_id,
            "approval_id": approval_id,
            "batch_proposal_id": index.batch_proposal_id,
            "status": result["status"],
            "published": result["published"],
            "published_at": result["published_at"],
            "dataset_count": result["dataset_count"],
            "reviewer": index.reviewer,
            "reviewed_at": index.reviewed_at,
            "reason_code": index.reason_code,
        })

    return {
        "source": source,
        "batch_id": batch_id,
        "total": len(approvals),
        "approvals": approvals,
    }
