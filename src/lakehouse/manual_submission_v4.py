"""Prepare and optionally submit a manual correction proposal."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid

from pathlib import Path

from hf_omop_demo.schema_spec import SCHEMA_SPEC

from lakehouse.bronze_reader import get_s3_client

from lakehouse.silver_publication_v4 import (
    read_json,
    write_once,
)

from lakehouse.validation_contract_v4 import digest
from lakehouse.correction_storage_v4 import read_json_rows

from lakehouse.manual_edit_policy_v4 import (
    build_manual_proposal,
)


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify_selection(s3, manifest, key, base):

    require(
        manifest["status"] == "CANDIDATES_PREPARED"
        and manifest["selection_id"] == base["selection_id"]
        and manifest["proposal_manifest_sha256"]
        == base["proposal_manifest_sha256"]
        and manifest["mapping_plan_sha256"]
        == base["mapping_plan"]["plan_sha256"],
        "Selection input identity mismatch",
    )

    prefix = key.rsplit("/", 1)[0]

    artifact = manifest["artifact"]

    require(
        prefix == base["output_prefix"]
        and artifact["path"]
        == "s3a://silver/" + prefix + "/candidates"
        and artifact["version"] == 0,
        "Candidate artifact mismatch",
    )

    log = s3.head_object(
        Bucket="silver",
        Key=prefix
        + "/candidates/_delta_log/"
        + "00000000000000000000.json",
    )

    require(
        log["ETag"] == artifact["delta_log_etag"],
        "Candidate Delta log changed",
    )


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--manifest-key", required=True
    )

    choice = parser.add_mutually_exclusive_group(
        required=True
    )

    choice.add_argument("--kind")
    choice.add_argument("--issue-id")

    parser.add_argument(
        "--show-context", action="store_true"
    )

    parser.add_argument(
        "--submit", action="store_true"
    )

    parser.add_argument("--context-id")
    args = parser.parse_args()

    if args.context_id:
        require(
            re.fullmatch(r"[a-f0-9]{32}", args.context_id),
            "Invalid context ID",
        )

    s3 = get_s3_client()

    try:

        selection = read_json(
            s3, args.manifest_key
        )

        selection_sha = digest(selection)

        context_id = args.context_id or uuid.uuid4().hex

        prefix = args.manifest_key.rsplit("/", 1)[0]

        context_prefix = (
            prefix
            + "/contexts/context_id="
            + context_id
        )

        config = (
            ROOT / "src/lakehouse"
            / "dq_config/unit_mapping.csv"
        )

        config_sha = hashlib.sha256(
            config.read_bytes()
        ).hexdigest()

        with tempfile.TemporaryDirectory(
            prefix="medharmoniq-plan.",
            dir="/tmp",
        ) as directory:

            tmp = Path(directory)
            tmp.chmod(0o755)

            base_path = tmp / "base.json"
            plan_path = tmp / "plan.json"

            command = [
                sys.executable,
                "-m",
                "lakehouse.manual_selection_plan_v4",
                "--manifest-key",
                selection["proposal_manifest_key"],
                "--selection-id",
                selection["selection_id"],
                "--output",
                str(base_path),
            ]

            subprocess.run(
                command,
                cwd=ROOT,
                check=True,
            )

            base = json.loads(
                base_path.read_text()
            )

            verify_selection(
                s3,
                selection,
                args.manifest_key,
                base,
            )

            plan = {
                **base,
                "context_id": context_id,
                "context_prefix": context_prefix,
                "selection_manifest_sha256":
                    selection_sha,
                "candidate_artifact":
                    selection["artifact"],
                "measurement_columns":
                    sorted(
                        SCHEMA_SPEC["measurement"]["columns"]
                    ),
                "unit_config_sha256":
                    config_sha,
                "kind": args.kind,
                "issue_id": args.issue_id,
            }

            plan_path.write_text(
                json.dumps(plan)
            )

            plan_path.chmod(0o644)

            env = {
                **os.environ,
                "MEDHARMONIQ_PLAN_FILE":
                    str(plan_path),
                "MEDHARMONIQ_ENABLE_IF": "0",
            }

            with subprocess.Popen(
                [
                    "bash",
                    "src/lakehouse/run_spark.sh",
                    "manual_context_v4.py",
                ],
                cwd=ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            ) as proc:

                for line in proc.stdout:

                    if re.match(
                        r"^\d{2}/\d{2}/\d{2}.* (INFO|DEBUG) ",
                        line,
                    ):
                        continue

                    if line.startswith("[Stage "):
                        continue

                    print(line, end="", flush=True)

                require(
                    proc.wait() == 0,
                    "Manual context Spark job failed",
                )

            def reverify():

                subprocess.run(
                    command + ["--verify-only"],
                    cwd=ROOT,
                    check=True,
                )

                current = read_json(
                    s3, args.manifest_key
                )

                require(
                    digest(current) == selection_sha,
                    "Candidate selection changed",
                )

                verify_selection(
                    s3,
                    current,
                    args.manifest_key,
                    base,
                )

                require(
                    hashlib.sha256(
                        config.read_bytes()
                    ).hexdigest() == config_sha,
                    "Unit configuration changed",
                )

            reverify()

            s3.head_object(
                Bucket="silver",
                Key=context_prefix + "/data/_SUCCESS",
            )

            rows = read_json_rows(
                s3, context_prefix + "/data/"
            )

            require(
                len(rows) == 1,
                "Invalid context artifact",
            )

            payload = rows[0]["context_json"]

            context_sha = hashlib.sha256(
                payload.encode("utf-8")
            ).hexdigest()

            require(
                context_sha == rows[0]["context_sha256"],
                "Context checksum mismatch",
            )

            context = json.loads(payload)

            require(
                context["context_id"] == context_id
                and context["selection_manifest_sha256"]
                == selection_sha
                and context["unit_config_sha256"]
                == config_sha,
                "Context identity mismatch",
            )

            context_key = context_prefix + "/manifest.json"

            context_manifest = {
                "schema_version": 1,
                "status": "CONTEXT_PREPARED",
                "context_id": context_id,
                "context_sha256": context_sha,
                "context_prefix": context_prefix,
                "selection_manifest_key": args.manifest_key,
                "selection_manifest_sha256": selection_sha,
            }

            write_once(
                s3,
                context_key,
                context_manifest,
            )

            print("[PASS] Manual context publication")
            print("CONTEXT KEY:", context_key)
            print("CONTEXT SHA256:", digest(context_manifest))


            if args.show_context or args.submit:

                row = context["before_row"]

                print("\nLOCAL REVIEW ONLY")

                print(json.dumps({
                    "kind": context["candidate"]["kind"],
                    "label": row["measurement_source_value"],
                    "current_value": row["value_as_number"],
                    "current_unit": row["unit_source_value"],
                    "source": context["source_context"],
                    "allowed_units": context["unit_options"],
                }, ensure_ascii=False, indent=2))

            if args.submit:

                print(
                    "\nSubmit only after checking the actual "
                    "source document. Do not guess values."
                )

                value = input("New value or unit: ")
                reviewer = input("Reviewer: ")
                source_ref = input("Source document reference: ")
                reason = input("Correction reason: ")

                confirm_unit = False

                if context["candidate"]["kind"] == (
                    "MEASUREMENT_UNIT_UNMAPPED"
                ):
                    confirm_unit = (
                        input(
                            "Existing number is already expressed "
                            "in the new unit? [YES/no]: "
                        ).strip() == "YES"
                    )

                proposal = build_manual_proposal(
                    context,
                    value,
                    reviewer,
                    reason,
                    source_ref,
                    confirm_existing_unit=confirm_unit,
                )

                print("Operations:", proposal["operation_count"])
                print("Status: PENDING_REVIEW")

                require(
                    input(
                        "Publish proposal only? [YES/no]: "
                    ).strip() == "YES",
                    "Submission cancelled",
                )

                reverify()

                require(
                    read_json(s3, context_key)
                    == context_manifest,
                    "Context manifest changed",
                )

                proposal_prefix = (
                    "manual_proposals_v4/"
                    + prefix.split("/", 1)[1]
                    + "/manual_proposal_id="
                    + proposal["manual_proposal_id"]
                )

                write_once(
                    s3,
                    proposal_prefix + "/manifest.json",
                    {
                        "schema_version": 1,
                        "status": "PENDING_REVIEW",
                        "identity": selection["identity"],
                        "context_manifest_key": context_key,
                        "context_manifest_sha256":
                            digest(context_manifest),
                        "selection_manifest_key":
                            args.manifest_key,
                        "proposal": proposal,
                        "cdm_mutations": 0,
                    },
                )

                print("[PASS] Manual proposal publication")
                print(
                    "OUTPUT: s3a://silver/"
                    + proposal_prefix + "/manifest.json"
                )

            else:
                print("MODE: CONTEXT INSPECTION ONLY")

            print("CDM MUTATIONS: 0")
            print("RESULT: PASS")

    finally:
        s3.close()


if __name__ == "__main__":
    main()
