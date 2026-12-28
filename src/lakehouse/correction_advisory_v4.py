"""Advisory-only LLM enrichment for published proposals."""

import argparse
import hashlib
import json
import logging
import os
import re
import tempfile
import uuid

from pathlib import Path
from dotenv import load_dotenv

from agent.correction.llm import CorrectionLLM
from lakehouse.batch_advisory_v4 import BatchAdvisoryV4

from lakehouse.bronze_reader import get_s3_client

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest


logging.basicConfig(level=logging.WARNING)

SAFE_TABLES = {
    "person",
    "condition_occurrence",
    "measurement",
    "drug_exposure",
    "patient_year_features",
}


from lakehouse.proposal_stream_v4 import read_proposal_stream


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--manifest-key",
        required=True,
    )

    parser.add_argument(
        "--allow-remote-ai",
        action="store_true",
    )

    parser.add_argument(
        "--batch-size", type=int, default=5
    )

    parser.add_argument(
        "--rpm", type=int, default=6
    )

    parser.add_argument(
        "--refresh-cache", action="store_true"
    )

    args = parser.parse_args()

    if not args.allow_remote_ai:
        raise RuntimeError(
            "Explicit advisory authorization required"
        )

    load_dotenv(
        Path(__file__).resolve().parents[2] / ".env",
        override=False,
    )

    os.environ["CORRECTION_ALLOW_LLM_EDITS"] = "0"

    llm = CorrectionLLM.from_env()

    if llm is None:
        raise RuntimeError("Correction LLM is not configured")

    s3 = get_s3_client()

    try:

        manifest = read_json(s3, args.manifest_key)

        if (
            manifest["status"] != "PUBLISHED"
            or manifest["mode"] != "RULE_ONLY"
        ):
            raise RuntimeError(
                "Expected published Rule-only proposals"
            )

        prefix = args.manifest_key.rsplit("/", 1)[0]
        proposals_key = manifest["proposals_key"]

        if proposals_key != prefix + "/proposals.jsonl":
            raise RuntimeError("Proposal path mismatch")

        original_sha = manifest["proposals_sha256"]
        original_manifest_sha = digest(manifest)

        results = []
        metadata_list = []
        seen = set()
        success = 0
        fallback = 0

        print("========== LLM ADVISORY V4 ==========")
        print("BACKEND:", llm.name)
        print("MODE: ADVISORY ONLY")
        print("PATIENT RECORDS SENT: 0")

        with tempfile.TemporaryFile(mode="w+b") as stream:

            actual_sha = read_proposal_stream(
                s3,
                proposals_key,
                stream,
            )

            if actual_sha != original_sha:
                raise RuntimeError(
                    "Proposal checksum mismatch"
                )

            stream.seek(0)

            for line in stream:

                if not line.strip():
                    continue

                proposal = json.loads(line)

                gid = proposal["group_id"]

                if gid in seen:
                    raise RuntimeError("Duplicate group ID")

                seen.add(gid)

                rule = proposal["rule_id"]

                table = str(
                    proposal.get("table") or ""
                ).lower()

                if not re.fullmatch(
                    r"[A-Za-z0-9_]{1,96}",
                    rule,
                ):
                    raise ValueError("Invalid rule ID")

                if table not in SAFE_TABLES:
                    table = "unknown"

                fix_type = proposal["fix_type"]

                if not re.fullmatch(
                    r"[A-Z0-9_]{1,96}",
                    fix_type,
                ):
                    raise ValueError("Invalid fix type")

                # Only controlled metadata may reach the LLM.
                # No IDs, source rows, old/new values or findings.
                draft = {
                    "fix_type": fix_type,
                    "has_deterministic_ops":
                        bool(proposal["ops"]),
                }

                description = (
                    "Giải thích phương án tất định; "
                    "không đề xuất giá trị lâm sàng mới."
                    if proposal["ops"]
                    else
                    "Giải thích lý do cần người duyệt "
                    "hoặc đối chiếu dữ liệu nguồn."
                )

                record = {
                    "group_id": gid,
                    "rule_id": rule,
                    "proposal_fingerprint":
                        proposal["fingerprint"],
                }

                results.append(record)

                metadata_list.append({
                    "rule_id": rule,
                    "table": table,
                    "fix_type": fix_type,
                    "has_deterministic_ops":
                        draft["has_deterministic_ops"],
                    "description": description,
                })

        if len(seen) != manifest[
            "summary"
        ]["total_proposals"]:
            raise RuntimeError("Proposal count mismatch")

        print("BATCH SIZE:", args.batch_size)
        print("RATE LIMIT:", args.rpm, "RPM")

        with BatchAdvisoryV4(
            llm,
            batch_size=args.batch_size,
            rpm=args.rpm,
            refresh_cache=args.refresh_cache,
        ) as adviser:

            advisory_results = adviser.run(
                metadata_list
            )

            cache_hits = adviser.cache_hits

        if len(advisory_results) != len(results):
            raise RuntimeError("Advisory count mismatch")

        for record, advice in zip(
            results, advisory_results
        ):
            record.update(advice)

            if advice["status"] == "SUCCESS":
                success += 1
            else:
                fallback += 1

            suffix = (
                " [CACHE]"
                if advice.get("cache_hit")
                else ""
            )

            print(
                f"{record['rule_id']:40} "
                f"{record['status']}{suffix}"
            )

        # Re-read the original proposal object.
        if read_proposal_stream(
            s3, proposals_key
        ) != original_sha:

            raise RuntimeError(
                "Original proposals changed"
            )

        if digest(
            read_json(s3, args.manifest_key)
        ) != original_manifest_sha:

            raise RuntimeError(
                "Original manifest changed"
            )

        advisory_run_id = uuid.uuid4().hex

        summary = {
            "total_proposals": len(results),
            "advice_success": success,
            "fallback": fallback,

            "batch_size": args.batch_size,
            "rate_limit_rpm": args.rpm,
            "cache_hits": cache_hits,

            "request_attempts":
                len(llm.request_metrics),

            "proposal_mutations": 0,
            "cdm_mutations": 0,
            "patient_records_sent": 0,
        }

        status = "SUCCESS" if fallback == 0 else "DEGRADED"

        advisory_key = (
            prefix
            + f"/advisory/advisory_run_id={advisory_run_id}"
            + "/manifest.json"
        )

        write_once(
            s3,
            advisory_key,
            {
                "schema_version": 1,
                "status": status,
                "mode": "ADVISORY_ONLY",

                "proposal_manifest_sha256":
                    original_manifest_sha,

                "proposals_sha256":
                    original_sha,

                "advisory_run_id": advisory_run_id,

                "advice": results,
                "request_metrics": llm.request_metrics,
                "summary": summary,
            },
        )

        print("========== ADVISORY SUMMARY ==========")
        print(json.dumps(summary, indent=2))
        print("[PASS] Original proposal integrity")
        print("OUTPUT: s3a://silver/" + advisory_key)
        print("RESULT:", status)

    finally:
        s3.close()


if __name__ == "__main__":
    main()
