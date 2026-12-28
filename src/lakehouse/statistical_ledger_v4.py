"""PostgreSQL history for lakehouse statistical verification."""

import json
import re

from sqlalchemy import text

from agent.review_lock import REVIEW_LOCK

from lakehouse.dq_results_reader_v4 import DQResultsReader
from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest

from lakehouse.statistical_decision_v4 import build_decision


MAX_SHARD_BYTES = 16 * 1024 * 1024

TABLE = "analytics.stat_review_event_v4"

DDL = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    dq_run_id VARCHAR(32) NOT NULL,
    issue_id VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL CHECK (version > 0),

    dq_manifest_sha256 VARCHAR(64) NOT NULL,
    evidence_sha256 VARCHAR(64) NOT NULL,

    decision TEXT NOT NULL CHECK (
        decision IN ('verified_valid', 'revoked')
    ),

    reviewer TEXT NOT NULL CHECK (
        length(trim(reviewer)) > 0
    ),

    reason TEXT NOT NULL CHECK (
        length(trim(reason)) >= 8
    ),

    event_json JSONB NOT NULL,

    decided_at TIMESTAMPTZ NOT NULL
        DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (dq_run_id, issue_id, version)
)
"""


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def lock(conn):

    conn.execute(
        text("""
        SELECT pg_advisory_xact_lock(
            CAST(:lock AS bigint)
        )
        """),
        {"lock": REVIEW_LOCK},
    )


def init_ledger(engine):

    with engine.begin() as conn:

        lock(conn)

        conn.exec_driver_sql(
            "CREATE SCHEMA IF NOT EXISTS analytics"
        )

        conn.exec_driver_sql(DDL)


def load_catalog(s3, key):

    manifest = read_json(s3, key)

    require(
        manifest["status"] == "REVIEW_CATALOG_PREPARED",
        "Statistical catalog not published",
    )

    identity = manifest["identity"]

    dq = DQResultsReader(
        s3, **identity
    ).manifest

    require(
        digest(dq) == manifest["dq_manifest_sha256"],
        "Published DQ identity changed",
    )

    prefix = key.rsplit("/", 1)[0]

    artifact = manifest["artifact"]

    require(
        artifact["path"]
        == "s3a://silver/" + prefix + "/catalog"
        and artifact["version"] == 0,
        "Invalid catalog artifact",
    )

    log = s3.head_object(
        Bucket="silver",
        Key=prefix
        + "/catalog/_delta_log/"
        + "00000000000000000000.json",
    )

    require(
        log["ETag"] == artifact["delta_log_etag"],
        "Catalog Delta log changed",
    )

    return manifest


def read_shard(s3, manifest, shard):

    require(
        bool(re.fullmatch(r"[a-f0-9]", shard)),
        "Invalid index shard",
    )

    rows = []
    consumed = 0

    for item in manifest["index"].get(shard, []):

        require(
            consumed + item["size"] <= MAX_SHARD_BYTES,
            "Review index shard exceeds safe read limit",
        )

        args = {
            "Bucket": "silver",
            "Key": item["key"],
            "IfMatch": item["etag"],
        }

        if item.get("version_id") is not None:
            args["VersionId"] = item["version_id"]

        response = s3.get_object(**args)
        body = response["Body"]

        try:
            raw = body.read(
                MAX_SHARD_BYTES - consumed + 1
            )
        finally:
            body.close()

        require(
            len(raw) == item["size"],
            "Review index size mismatch",
        )

        consumed += len(raw)

        require(
            consumed <= MAX_SHARD_BYTES,
            "Review index exceeds safe limit",
        )

        for line in raw.splitlines():

            if not line.strip():
                continue

            row = json.loads(line)

            require(
                row["issue_id"].startswith(shard),
                "Finding shard mismatch",
            )

            rows.append(row)

    return rows


def find_finding(s3, manifest, issue_id):

    require(
        bool(re.fullmatch(r"[a-f0-9]{32}", issue_id)),
        "Invalid issue ID",
    )

    matches = [
        row
        for row in read_shard(
            s3, manifest, issue_id[0]
        )
        if row["issue_id"] == issue_id
    ]

    require(
        len(matches) == 1,
        "Statistical finding missing or ambiguous",
    )

    return matches[0]


def latest_decision(conn, dq_run_id, issue_id):

    result = conn.execute(
        text(f"""
        SELECT event_json
        FROM {TABLE}
        WHERE dq_run_id = :run_id
          AND issue_id = :issue_id
        ORDER BY version DESC
        LIMIT 1
        """),
        {
            "run_id": dq_run_id,
            "issue_id": issue_id,
        },
    ).scalar_one_or_none()

    if isinstance(result, str):
        result = json.loads(result)

    return result


def append_event(
    conn,
    dq_run_id,
    finding,
    expected_version,
    decision,
    reviewer,
    reason,
    dq_manifest_sha256,
):
    """Caller must own the transaction and review lock."""

    previous = latest_decision(
        conn,
        dq_run_id,
        finding["issue_id"],
    )

    event = build_decision(
        finding,
        previous,
        expected_version,
        decision,
        reviewer,
        reason,
        dq_manifest_sha256=dq_manifest_sha256,
    )

    event["dq_run_id"] = dq_run_id

    conn.execute(
        text(f"""
        INSERT INTO {TABLE} (
            dq_run_id,
            issue_id,
            version,
            dq_manifest_sha256,
            evidence_sha256,
            decision,
            reviewer,
            reason,
            event_json
        ) VALUES (
            :dq_run_id,
            :issue_id,
            :version,
            :dq_manifest_sha256,
            :evidence_sha256,
            :decision,
            :reviewer,
            :reason,
            CAST(:event_json AS jsonb)
        )
        """),
        {
            **event,
            "event_json": json.dumps(event),
        },
    )

    return event


def record_decision(
    engine,
    s3,
    manifest_key,
    issue_id,
    expected_catalog_sha256,
    expected_evidence_sha256,
    expected_version,
    decision,
    reviewer,
    reason,
):

    with engine.begin() as conn:

        lock(conn)

        manifest = load_catalog(
            s3, manifest_key
        )

        require(
            digest(manifest) == expected_catalog_sha256,
            "Catalog changed since inspection",
        )

        from lakehouse.review_control_v4 import (
            RUN,
            DECISION,
        )

        identity = manifest["identity"]

        active = conn.execute(text(f"""
            SELECT
                correction_run_id,
                dq_run_id,
                dq_manifest_sha256,
                status
            FROM {RUN}
            WHERE source = :source
              AND batch_id = :batch_id
              AND status <> 'CLOSED'
        """), identity).mappings().first()

        require(
            active is not None
            and active["status"] == "OPEN"
            and active["dq_run_id"] == identity["dq_run_id"]
            and active["dq_manifest_sha256"]
            == manifest["dq_manifest_sha256"],
            "Statistical review blocked by correction lifecycle",
        )

        pending = conn.execute(text(f"""
            SELECT EXISTS (
                SELECT 1 FROM {DECISION}
                WHERE correction_run_id = :id
                  AND decision = 'approved_pending_apply'
            )
        """), {
            "id": active["correction_run_id"],
        }).scalar_one()

        require(
            not pending,
            "Approved correction requires execution and DQ recheck",
        )

        finding = find_finding(
            s3, manifest, issue_id
        )

        require(
            finding["evidence_sha256"]
            == expected_evidence_sha256,
            "Finding evidence changed",
        )

        return append_event(
            conn,
            manifest["identity"]["dq_run_id"],
            finding,
            expected_version,
            decision,
            reviewer,
            reason,
            manifest["dq_manifest_sha256"],
        )
