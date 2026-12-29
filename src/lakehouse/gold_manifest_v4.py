"""Verify Gold artifacts and publish immutable manifest."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

from botocore.exceptions import ClientError

from lakehouse.validation_contract_v4 import (
    canonical_bytes,
    digest,
    MAX_BYTES,
)

TABLES = (
    "person",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def iter_heads(s3, bucket, items, key_of):
    items = iter(items)

    def fetch(item):
        return s3.head_object(
            Bucket=bucket, Key=key_of(item)
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            batch = list(islice(items, 4))

            if not batch:
                return

            if len(batch) == 1:
                yield batch[0], fetch(batch[0])
            else:
                yield from zip(batch, pool.map(fetch, batch))


def build_manifest(s3, plan, receipt):

    a = plan["assessment"]
    stage = receipt["stage"]
    prefix = plan["output_prefix"]

    require(
        receipt["release_plan_sha256"] == digest(plan)
        and receipt["passed"] is True
        and receipt["cdm_mutations"] == 0
        and stage["silver_mutations"] == 0
        and stage["eligible_people"] == a["eligible_people"],
        "Invalid Gold execution receipt",
    )

    for field in (
        "total_people",
        "eligible_people",
        "excluded_people",
        "threshold",
        "population_errors",
        "dq_run_id",
        "dq_manifest_sha256",
        "review_sha256",
    ):
        require(
            receipt[field] == a[field],
            f"Gold receipt mismatch: {field}",
        )

    expected = {
        name
        for table in TABLES
        for name in (table, f"_{table}_lineage")
    }

    require(
        set(stage["artifacts"]) == expected
        and set(stage["gold_counts"]) == set(TABLES),
        "Incomplete Gold artifacts",
    )

    counts = stage["gold_counts"]

    require(
        counts["person"] == a["eligible_people"]
        and sum(counts.values()) == stage["total_gold_rows"],
        "Gold row count mismatch",
    )

    artifacts = {}
    entries = []

    for name in sorted(expected):

        artifact = stage["artifacts"][name]

        relative = (
            f"tables/{name}"
            if name in TABLES else
            f"lineage/{name}"
        )

        path = f"s3a://gold/{prefix}/{relative}"

        require(
            artifact["path"] == path
            and artifact["version"] == 0
            and type(artifact["rows"]) is int
            and artifact["rows"] >= 0,
            f"Invalid Gold artifact: {name}",
        )

        if name in TABLES:

            require(
                artifact["rows"] == counts[name],
                f"Gold count mismatch: {name}",
            )

        key = (
            f"{prefix}/{relative}/_delta_log/"
            "00000000000000000000.json"
        )

        entries.append((name, artifact, key))

    for (name, artifact, key), head in iter_heads(
        s3, "gold", entries, lambda item: item[2]
    ):
        artifacts[name] = {
            **artifact,
            "delta_log_receipt": {
                "key": key,
                "etag": head["ETag"],
                "size_bytes": head["ContentLength"],
                "version_id": head.get("VersionId"),
            },
        }

    return {
        "schema_version": 1,
        "status": "STAGED_VERIFIED",
        "release_id": plan["release_id"],
        "release_plan_sha256": digest(plan),
        "assessment_sha256": plan["assessment_sha256"],
        "source": a["source"],
        "batch_id": a["batch_id"],
        "approval_id": a["approval_id"],
        "attempt_id": a["attempt_id"],
        "correction_run_id": a["correction_run_id"],
        "dq_run_id": a["dq_run_id"],
        "dq_manifest_sha256": a["dq_manifest_sha256"],
        "silver_publication_sha256":
            a["silver_publication_sha256"],
        "review_sha256": a["review_sha256"],
        "partial": a["partial"],
        "reviewer": plan["reviewer"],
        "reason": plan["reason"],
        "threshold": a["threshold"],
        "total_people": a["total_people"],
        "eligible_people": a["eligible_people"],
        "gold_counts": counts,
        "total_gold_rows": stage["total_gold_rows"],
        "artifacts": artifacts,
    }


def read_manifest(s3, key, expected_sha):

    body = s3.get_object(
        Bucket="gold", Key=key,
    )["Body"]

    try:
        payload = body.read(MAX_BYTES + 1)
    finally:
        body.close()

    require(
        0 < len(payload) <= MAX_BYTES
        and hashlib.sha256(payload).hexdigest()
            == expected_sha,
        "Gold manifest hash mismatch",
    )

    document = json.loads(payload)

    require(
        canonical_bytes(document) == payload,
        "Invalid Gold manifest encoding",
    )

    return document


def write_manifest(s3, plan, manifest):

    key = plan["output_prefix"] + "/manifest.json"
    payload = canonical_bytes(manifest)
    sha = digest(manifest)

    try:
        s3.put_object(
            Bucket="gold",
            Key=key,
            Body=payload,
            ContentType="application/json",
            Metadata={"sha256": sha},
            IfNoneMatch="*",
        )
    except ClientError as exc:

        if exc.response["Error"]["Code"] not in (
            "412", "PreconditionFailed",
        ):
            raise

    require(
        read_manifest(s3, key, sha) == manifest,
        "Gold manifest publication conflict",
    )

    return key, sha
