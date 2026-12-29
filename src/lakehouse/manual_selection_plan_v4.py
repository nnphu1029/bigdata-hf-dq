"""Build verified, read-only manual candidate selection plan."""

import argparse
import json
import re

from pathlib import Path

from lakehouse.bronze_reader import get_s3_client
from lakehouse.correction_input_resolver_v4 import resolve_inputs

from lakehouse.silver_publication_v4 import (
    read_json,
    read_published,
    write_once,
)

from lakehouse.compile_mapping_plan_v3 import compile_batch
from lakehouse.correction_storage_v4 import read_json_rows
from lakehouse.validation_contract_v4 import digest

from lakehouse.correction_advisory_v4 import (
    read_proposal_stream,
)

from lakehouse.manual_policy_v4 import PRIORITY


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--manifest-key",
        required=True,
    )

    parser.add_argument(
        "--output",
        required=True,
    )

    parser.add_argument(
        "--verify-only",
        action="store_true",
    )

    parser.add_argument(
        "--selection-id",
        required=True,
    )

    parser.add_argument(
        "--publish",
        action="store_true",
    )

    args = parser.parse_args()

    require(
        re.fullmatch(r"[a-f0-9]{32}", args.selection_id),
        "Invalid selection ID",
    )

    require(
        not args.publish or args.verify_only,
        "Publication requires verification",
    )

    s3 = get_s3_client()

    try:

        proposal = read_json(
            s3, args.manifest_key
        )

        require(
            proposal["status"] == "PUBLISHED"
            and proposal["mode"] == "RULE_ONLY",
            "Proposal publication not accepted",
        )

        contract = proposal["contract"]

        identity = {
            field: contract[field]
            for field in (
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
            "Correction predecessor mismatch",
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

        require(
            proposal["proposals_key"]
            == args.manifest_key.rsplit("/", 1)[0]
            + "/proposals.jsonl",
            "Proposal path mismatch",
        )

        require(
            read_proposal_stream(
                s3, proposal["proposals_key"]
            ) == proposal["proposals_sha256"],
            "Proposal checksum mismatch",
        )

        require(
            dq["summary"]["total_issues"]
            == proposal["summary"]["total_issues"],
            "Issue count mismatch",
        )

        require(
            dq["summary"]["issue_groups"]
            == proposal["summary"]["total_proposals"],
            "Proposal group count mismatch",
        )

        mapping = compile_batch(
            s3,
            identity["source"],
            identity["batch_id"],
            identity["approval_id"],
        )

        published = read_published(
            s3,
            identity["source"],
            identity["batch_id"],
            identity["approval_id"],
            identity["attempt_id"],
            allow_partial=identity["allow_partial"],
        )

        require(
            mapping["plan_sha256"] == published["plan_sha256"],
            "Approved mapping plan changed",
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
                    "Correction artifact identity changed",
                )

        prefix = args.manifest_key.rsplit("/", 1)[0]

        require(
            prefix.startswith("correction_proposals_v4/"),
            "Invalid proposal prefix",
        )

        output_prefix = (
            "manual_candidates_v4/"
            + prefix.split("/", 1)[1]
            + "/selection_id=" + args.selection_id
        )

        print("[PASS] Approved mapping identity")

        plan = {
            "schema_version": 1,
            "mode": "READ_ONLY_MANUAL_SELECTION",
            "identity": identity,
            "proposal_manifest_sha256": digest(proposal),
            "proposals_sha256": proposal["proposals_sha256"],
            "proposals_path":
                "s3a://silver/" + proposal["proposals_key"],

            "measurement_artifact":
                silver["artifacts"]["measurement"],

            "issues_artifact":
                dq["artifacts"]["issues_detail"],

            "total_issues":
                dq["summary"]["total_issues"],

            "total_proposals":
                proposal["summary"]["total_proposals"],

            "total_operations":
                proposal["summary"]["total_operations"],

            "priority": PRIORITY,
            "selection_id": args.selection_id,
            "output_prefix": output_prefix,
            "correction": contract,
            "mapping_plan": mapping,
        }

        path = Path(args.output)

        if args.verify_only:

            existing = json.loads(
                path.read_text()
            )

            require(
                existing == plan,
                "Selection input changed",
            )

            print("[PASS] Selection input re-verification")

            if args.publish:

                receipts = read_json_rows(
                    s3, output_prefix + "/receipt/"
                )

                require(
                    len(receipts) == 1,
                    "Invalid selection receipt count",
                )

                s3.head_object(
                    Bucket="silver",
                    Key=output_prefix + "/receipt/_SUCCESS",
                )

                receipt = receipts[0]

                require(
                    receipt["selection_id"] == args.selection_id
                    and receipt["proposal_manifest_sha256"]
                    == plan["proposal_manifest_sha256"]
                    and receipt["cdm_mutations"] == 0,
                    "Selection receipt identity mismatch",
                )

                require(
                    receipt["candidate_count"]
                    == receipt["source_matched"]
                    + receipt["review_required"],
                    "Candidate receipt count mismatch",
                )

                s3.head_object(
                    Bucket="silver",
                    Key=output_prefix + "/serving/_SUCCESS",
                )

                require(
                    receipt["serving_rows"]
                    == receipt["candidate_count"],
                    "Manual serving coverage mismatch",
                )

                log_key = (
                    output_prefix
                    + "/candidates/_delta_log/"
                    + "00000000000000000000.json"
                )

                log = s3.head_object(
                    Bucket="silver",
                    Key=log_key,
                )

                manifest_key = output_prefix + "/manifest.json"

                write_once(
                    s3,
                    manifest_key,
                    {
                        "schema_version": 1,
                        "status": "CANDIDATES_PREPARED",
                        "identity": identity,
                        "selection_id": args.selection_id,
                        "proposal_manifest_key": args.manifest_key,
                        "proposal_manifest_sha256":
                            plan["proposal_manifest_sha256"],
                        "proposals_sha256":
                            plan["proposals_sha256"],
                        "mapping_plan_sha256":
                            mapping["plan_sha256"],
                        "correction": contract,
                        "artifact": {
                            "path":
                                "s3a://silver/"
                                + output_prefix
                                + "/candidates",
                            "version": 0,
                            "delta_log_etag": log["ETag"],
                            "rows": receipt["candidate_count"],
                        },
                        "summary": receipt,
                    },
                )

                print("[PASS] Manual candidate publication")
                print("OUTPUT: s3a://silver/" + manifest_key)

        else:

            path.write_text(
                json.dumps(
                    plan,
                    ensure_ascii=False,
                    indent=2,
                )
            )

            print("[PASS] Manual selection input contract")

    finally:
        s3.close()


if __name__ == "__main__":
    main()
