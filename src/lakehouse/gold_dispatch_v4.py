"""Dispatch Gold requests without shell interpolation."""

import json
import re
import subprocess
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_id(value):

    require(
        isinstance(value, str)
        and bool(re.fullmatch(r"[a-f0-9]{32}", value)),
        "Invalid Gold identifier",
    )

    return value


def main():

    raw = sys.stdin.buffer.read(16385)

    require(len(raw) <= 16384, "Request too large")

    request = json.loads(raw)

    require(isinstance(request, dict), "Invalid request")

    mode = request.get("mode")

    if mode == "assess":

        require(
            set(request) == {
                "mode", "source", "batch_id",
                "assessment_id", "threshold",
                "allow_partial",
            },
            "Invalid assessment fields",
        )

        require(
            bool(re.fullmatch(
                r"[A-Za-z0-9_-]{1,128}",
                request["source"],
            )),
            "Invalid source",
        )

        require(
            type(request["threshold"]) is int
            and 1 <= request["threshold"] <= 100
            and type(request["allow_partial"]) is bool,
            "Invalid assessment policy",
        )

        command = [
            sys.executable,
            "-m", "lakehouse.run_gold_gate_v4",
            "--source", request["source"],
            "--batch-id", validate_id(request["batch_id"]),
            "--assessment-id",
            validate_id(request["assessment_id"]),
            "--threshold", str(request["threshold"]),
        ]

        if request["allow_partial"]:
            command.append("--allow-partial")

        subprocess.run(command, check=True)

    elif mode == "approve":

        require(
            set(request) == {
                "mode", "batch_id", "assessment_id",
                "release_id", "assessment_sha256",
                "reviewer", "reason", "confirmed",
                "expected_count", "expected_threshold",
                "accept_partial",
            },
            "Invalid approval fields",
        )

        from hf_omop_demo.db import get_engine
        from lakehouse.bronze_reader import get_s3_client
        from lakehouse.gold_approval_v4 import approve_release

        batch_id = validate_id(request["batch_id"])
        assessment_id = validate_id(request["assessment_id"])

        validate_id(request["release_id"])

        key = (
            "gold_preparation_v4/"
            f"batch_id={batch_id}/"
            f"assessment_id={assessment_id}/assessment.json"
        )

        params = {
            k: v for k, v in request.items()
            if k not in ("mode", "batch_id", "assessment_id")
        }

        engine = get_engine()
        s3 = get_s3_client()

        try:

            result = approve_release(
                engine, s3, key, **params,
            )

            print("RELEASE ID:", result["release_id"])
            print("RELEASE STATUS:", result["status"])

        finally:
            engine.dispose()
            s3.close()

    elif mode == "execute":

        require(
            set(request) == {"mode", "release_id"},
            "Invalid execution fields",
        )

        subprocess.run([
            sys.executable,
            "-m", "lakehouse.run_gold_release_v4",
            "--release-id",
            validate_id(request["release_id"]),
        ], check=True)

    else:
        raise ValueError("Unsupported Gold mode")

    print("GOLD DISPATCH: SUCCESS")


if __name__ == "__main__":
    main()
