"""Dispatch correction lifecycle requests without shell interpolation."""

import json
import re
import subprocess
import sys

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_id(value):

    require(
        isinstance(value, str)
        and re.fullmatch(r"[a-f0-9]{32}", value),
        "Invalid lifecycle ID",
    )

    return value


def build_command(request):

    require(
        isinstance(request, dict),
        "Invalid lifecycle request",
    )

    mode = request.get("mode")

    partial = request.get("allow_partial", False)

    require(
        type(partial) is bool,
        "Invalid allow_partial",
    )

    if mode == "execute":

        require(
            set(request) <= {
                "mode",
                "correction_run_id",
                "allow_partial",
            },
            "Unexpected execution fields",
        )

        command = [
            "run_execution_pipeline_v4",
            "--correction-run-id",
            validate_id(request.get("correction_run_id")),
        ]

    elif mode == "rollback":

        require(
            set(request) <= {
                "mode",
                "execution_id",
                "reviewer",
                "reason",
                "confirm",
            },
            "Unexpected rollback fields",
        )

        from lakehouse.run_rollback_pipeline_v4 import (
            validate_request,
        )

        execution_id = validate_id(
            request.get("execution_id")
        )

        reviewer = request.get("reviewer")
        reason = request.get("reason")

        require(
            isinstance(reviewer, str)
            and isinstance(reason, str),
            "Invalid review input",
        )

        validate_request(
            execution_id, reviewer, reason
        )

        require(
            request.get("confirm") is True,
            "Explicit rollback confirmation required",
        )

        command = [
            "run_rollback_pipeline_v4",
            "--execution-id", execution_id,
            "--reviewer", reviewer,
            "--reason", reason,
            "--confirm",
        ]

    elif mode == "successor":

        require(
            set(request) <= {
                "mode",
                "execution_id",
                "allow_partial",
            },
            "Unexpected successor fields",
        )

        command = [
            "run_next_correction_v4",
            "--predecessor-execution-id",
            validate_id(request.get("execution_id")),
        ]

    else:

        raise ValueError("Unsupported lifecycle mode")

    if partial and mode in ("execute", "successor"):
        command.append("--allow-partial")

    return [
        sys.executable,
        "-m",
        "lakehouse." + command[0],
        *command[1:],
    ]


def main():

    raw = sys.stdin.buffer.read(16385)

    require(
        len(raw) <= 16384,
        "Lifecycle request too large",
    )

    request = json.loads(raw)

    command = build_command(request)

    print(
        "LIFECYCLE MODE:",
        request["mode"],
        flush=True,
    )

    result = subprocess.run(
        command,
        cwd=ROOT,
        check=False,
    )

    require(
        result.returncode == 0,
        "Correction lifecycle failed",
    )

    print("LIFECYCLE RESULT: SUCCESS")


if __name__ == "__main__":
    main()
