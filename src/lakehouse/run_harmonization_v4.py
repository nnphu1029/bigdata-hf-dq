import argparse
import json
import logging

from lakehouse.hospital_feedback import notify_hospital

from lakehouse.bronze_reader import get_s3_client
from lakehouse.run_stage_v4 import run as stage
from lakehouse.run_validation_v4 import run as validate
from lakehouse.silver_publication_v4 import (
    publish, read_published, identity_prefix,
)


def run(source, batch_id, approval_id,
        allow_partial=False, attempt_id=None,
        report_sha=None):

    if report_sha and not attempt_id:
        raise ValueError("Report requires attempt ID")

    if attempt_id is None:
        attempt_id = stage(
            source, batch_id, approval_id, allow_partial
        )

    identity_prefix(
        source, batch_id, approval_id, attempt_id
    )

    if report_sha is None:
        report_sha = validate(
            source, batch_id, approval_id,
            attempt_id, allow_partial
        )["sha256"]

    s3 = get_s3_client()

    try:
        result = publish(
            s3, source, batch_id, approval_id,
            attempt_id, report_sha, allow_partial
        )

        manifest = read_published(
            s3, source, batch_id, approval_id,
            attempt_id, allow_partial
        )

        try:
            feedback = notify_hospital(s3, manifest)
        except Exception as exc:
            logging.warning(
                "Hospital feedback failed: %s",
                type(exc).__name__,
            )
            feedback = {"status": "FEEDBACK_FAILED"}

        return {
            "manifest_key": result["manifest_key"],
            "manifest": manifest,
            "hospital_feedback": feedback,
        }
    finally:
        s3.close()


def main():
    parser = argparse.ArgumentParser()

    for name in ("source", "batch-id", "approval-id"):
        parser.add_argument("--" + name, required=True)

    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--attempt-id")
    parser.add_argument("--report-sha")

    result = run(**vars(parser.parse_args()))

    print(
        "HARMONIZATION_RESULT_JSON="
        + json.dumps(result, separators=(",", ":")),
        flush=True,
    )


if __name__ == "__main__":
    main()
