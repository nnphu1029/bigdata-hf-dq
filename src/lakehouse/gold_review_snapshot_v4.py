"""Bounded statistical review export for Gold."""

import hashlib

from sqlalchemy import text

from lakehouse.statistical_ledger_v4 import TABLE
from lakehouse.silver_publication_v4 import write_once
from lakehouse.validation_contract_v4 import canonical_bytes

MAX_SHARD_BYTES = 8 * 1024 * 1024


def iter_latest_events(conn, dq_run_id):

    exists = conn.execute(
        text("SELECT to_regclass(:name)"),
        {"name": TABLE},
    ).scalar_one()

    if exists is None:
        return

    query = text(f"""
        SELECT DISTINCT ON (issue_id)
            issue_id,
            version,
            decision,
            dq_manifest_sha256,
            evidence_sha256,
            event_json
        FROM {TABLE}
        WHERE dq_run_id = :run
        ORDER BY issue_id, version DESC
    """).execution_options(yield_per=1000)

    with conn.execute(query, {
        "run": dq_run_id,
    }) as result:

        for row in result.mappings():

            event = row["event_json"]

            for field in (
                "issue_id",
                "version",
                "decision",
                "dq_manifest_sha256",
                "evidence_sha256",
            ):
                if event[field] != row[field]:
                    raise RuntimeError(
                        f"Review ledger mismatch: {field}"
                    )

            if event["dq_run_id"] != dq_run_id:
                raise RuntimeError("Review run mismatch")

            yield {
                key: event[key]
                for key in (
                    "issue_id",
                    "person_id",
                    "rule_id",
                    "record_id",
                    "event_timestamp",
                    "evidence_sha256",
                    "source_evidence_sha256",
                    "dq_run_id",
                    "dq_manifest_sha256",
                    "version",
                    "decision",
                )
            }


def publish_snapshot(conn, s3, contract, prefix):

    shards = []
    buffer = bytearray()
    fingerprint = hashlib.sha256()
    count = 0
    shard_rows = 0

    def flush():

        nonlocal shard_rows

        if not buffer:
            return

        payload = bytes(buffer)
        sha = hashlib.sha256(payload).hexdigest()

        key = (
            f"{prefix}/decisions/"
            f"part-{len(shards):06d}.jsonl"
        )

        s3.put_object(
            Bucket="silver",
            Key=key,
            Body=payload,
            ContentType="application/x-ndjson",
            Metadata={"sha256": sha},
            IfNoneMatch="*",
        )

        receipt = s3.head_object(
            Bucket="silver",
            Key=key,
        )

        if (
            receipt["ContentLength"] != len(payload)
            or receipt["Metadata"].get("sha256") != sha
        ):
            raise RuntimeError("Snapshot receipt mismatch")

        shards.append({
            "key": key,
            "sha256": sha,
            "etag": receipt["ETag"],
            "version_id": receipt.get("VersionId"),
            "size_bytes": len(payload),
            "rows": shard_rows,
        })

        buffer.clear()
        shard_rows = 0

    for event in iter_latest_events(
        conn, contract["dq_run_id"]
    ):

        line = canonical_bytes(event) + b"\n"

        if len(line) > MAX_SHARD_BYTES:
            raise RuntimeError("Review event too large")

        if len(buffer) + len(line) > MAX_SHARD_BYTES:
            flush()

        buffer.extend(line)
        fingerprint.update(line)

        count += 1
        shard_rows += 1

    flush()

    manifest = {
        "schema_version": 1,
        "status": "SNAPSHOT_READY",
        "dq_run_id": contract["dq_run_id"],
        "dq_manifest_sha256":
            contract["dq_manifest_sha256"],
        "decision_count": count,
        "decisions_sha256": fingerprint.hexdigest(),
        "shards": shards,
    }

    write_once(
        s3,
        f"{prefix}/manifest.json",
        manifest,
    )

    return manifest
