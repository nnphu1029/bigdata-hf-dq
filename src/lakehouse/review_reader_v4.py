"""Verify immutable correction proposals for review."""

import hashlib
import json
import re
import tempfile

from dataclasses import asdict

from agent.correction.models import (
    FixOp,
    validate_proposal_ops,
)

from lakehouse.correction_input_resolver_v4 import (
    resolve_inputs,
)
from lakehouse.silver_publication_v4 import read_json
from lakehouse.validation_contract_v4 import digest

from lakehouse.proposal_stream_v4 import (
    read_proposal_stream,
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def read_verified_proposals(
    s3,
    manifest_key,
    selected_proposal_id=None,
):

    manifest = read_json(s3, manifest_key)

    require(
        manifest["status"] == "PUBLISHED"
        and manifest["mode"] == "RULE_ONLY",
        "Proposal manifest not accepted",
    )

    contract = manifest["contract"]

    run_id = manifest["correction_run_id"]

    require(
        bool(re.fullmatch(r"[a-f0-9]{32}", run_id)),
        "Invalid correction run identity",
    )

    identity = {
        key: contract[key]
        for key in (
            "source",
            "batch_id",
            "approval_id",
            "attempt_id",
            "dq_run_id",
        )
    }

    identity["allow_partial"] = bool(
        contract["partial"]
    )

    silver, dq, predecessor = resolve_inputs(
        s3, **identity
    )

    require(
        contract.get("predecessor_execution_id") == predecessor,
        "Predecessor execution mismatch",
    )

    require(
        silver["publication_sha256"]
        == contract["silver_publication_sha256"],
        "Silver publication changed",
    )

    require(
        digest(dq)
        == contract["dq_manifest_sha256"],
        "DQ publication changed",
    )

    for expected, current in (
        (contract["silver_artifacts"], silver["artifacts"]),
        (contract["dq_artifacts"], dq["artifacts"]),
    ):

        for name, artifact in expected.items():

            require(
                name in current
                and artifact["path"] == current[name]["path"]
                and artifact["version"] == current[name]["version"],
                "Proposal artifact identity changed",
            )

    prefix = manifest_key.rsplit("/", 1)[0]

    require(
        manifest["proposals_key"]
        == prefix + "/proposals.jsonl",
        "Invalid proposal object path",
    )

    proposals = {}
    selected_proposal = None

    with tempfile.TemporaryFile(mode="w+b") as stream:

        actual_sha = read_proposal_stream(
            s3, manifest["proposals_key"], stream
        )

        require(
            actual_sha == manifest["proposals_sha256"],
            "Proposal checksum mismatch",
        )

        stream.seek(0)

        for line in stream:

            if not line.strip():
                continue

            proposal = json.loads(line)

            gid = proposal["group_id"]

            require(
                bool(re.fullmatch(r"[a-f0-9]{32}", gid))
                and gid not in proposals,
                "Invalid or duplicated group identity",
            )

            require(
                proposal["correction_run_id"] == run_id,
                "Correction run mismatch",
            )

            for key in (
                "source",
                "batch_id",
                "approval_id",
                "attempt_id",
                "dq_run_id",
            ):

                require(
                    proposal[key] == identity[key],
                    "Proposal lineage mismatch",
                )

            require(
                proposal["status"] == "PENDING_REVIEW",
                "Proposal status is not reviewable",
            )

            ops = [
                FixOp.from_dict(item)
                for item in proposal["ops"]
            ]

            validate_proposal_ops(ops)

            serialized = [
                asdict(op)
                for op in ops
            ]

            fingerprint = hashlib.sha256(
                json.dumps(
                    serialized,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()[:16]

            require(
                fingerprint == proposal["fingerprint"],
                "Operation fingerprint mismatch",
            )

            require(
                len(ops) == proposal["operation_count"],
                "Operation count mismatch",
            )

            require(
                all(
                    op.table == proposal["table"]
                    for op in ops
                ),
                "Cross-table proposal rejected",
            )

            if gid == selected_proposal_id:
                selected_proposal = proposal

            proposals[gid] = {
                "proposal_id": gid,
                "group_id": gid,
                "rule_id": proposal["rule_id"],
                "origin": "agent",
                "risk": proposal["risk"],
                "ops_count": len(ops),
                "proposal_sha256": digest(proposal),
                "operations_sha256": digest(serialized),
            }

    summary = manifest["summary"]

    require(
        len(proposals) == summary["total_proposals"],
        "Proposal count mismatch",
    )

    require(
        sum(p["ops_count"] for p in proposals.values())
        == summary["total_operations"],
        "Total operation count mismatch",
    )

    require(
        sum(p["ops_count"] > 0 for p in proposals.values())
        == summary["fixable_proposals"],
        "Fixable proposal count mismatch",
    )

    require(
        summary["total_issues"]
        == dq["summary"]["total_issues"],
        "DQ issue count mismatch",
    )

    return {
        "correction_run_id": run_id,
        "source": identity["source"],
        "batch_id": identity["batch_id"],
        "dq_run_id": identity["dq_run_id"],

        "identity": identity,

        "manifest_key": manifest_key,
        "manifest_sha256": digest(manifest),
        "proposals_sha256": manifest["proposals_sha256"],
        "dq_manifest_sha256": contract["dq_manifest_sha256"],
        "silver_publication_sha256":
            contract["silver_publication_sha256"],

        "proposals": proposals,
        "selected_proposal": selected_proposal,
        "contract": contract,
        "input_manifest_sha256":
            manifest["input_manifest_sha256"],
    }
