"""Shared remote execution utilities for MedHarmoniQ."""

import os
import re


def remote_env(extra):
    root = os.getenv(
        "MEDHARMONIQ_REMOTE_ROOT",
        "~/bigdata-hf-dq"
    ).rstrip("/")

    target = os.getenv(
        "MEDHARMONIQ_SSH_TARGET",
        "ngocphu@192.168.1.186"
    )

    if (
        not re.fullmatch(
            r"(?:~/|/)[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*",
            root,
        )
        or ".." in root.split("/")
    ):
        raise ValueError("Invalid remote root")

    if not re.fullmatch(
        r"[A-Za-z0-9_][A-Za-z0-9_.-]*@[A-Za-z0-9][A-Za-z0-9_.-]*",
        target,
    ):
        raise ValueError("Invalid SSH target")

    return {
        **extra,
        "MH_REMOTE_ROOT": root,
        "MH_SSH_TARGET": target,
        "MH_SSH_KEY": os.getenv("MEDHARMONIQ_SSH_KEY", ""),
    }


SSH_PREAMBLE = r"""
set -euo pipefail
umask 077

MH_ROOT="${MH_REMOTE_ROOT:-~/bigdata-hf-dq}"
MH_HOST="${MH_SSH_TARGET:-ngocphu@192.168.1.186}"
MH_KEY="${MH_SSH_KEY:-$HOME/.ssh/id_ed25519_airflow}"

mh_ssh() {
    local ctl="$HOME/.cache/medharmoniq/ssh"

    mkdir -p -m 700 "$ctl"
    chmod 700 "$ctl"

    ssh -i "$MH_KEY" \
        -o BatchMode=yes \
        -o IdentitiesOnly=yes \
        -o StrictHostKeyChecking=yes \
        -o ConnectTimeout=15 \
        -o ServerAliveInterval=30 \
        -o ServerAliveCountMax=3 \
        -o ControlMaster=auto \
        -o ControlPersist=120 \
        -o ControlPath="$ctl/mux-%C" \
        "$MH_HOST" "$@"
}

mh_remote_path() {
    local rel="$1"

    [[ "$rel" =~ ^[A-Za-z0-9_./-]+$ ]]
    [[ "$rel" != *".."* ]]

    if [[ "$MH_ROOT" == "~/"* ]]; then
        printf '"$HOME"/%q/%q' "${MH_ROOT#\~/}" "$rel"
    else
        printf '%q' "$MH_ROOT/$rel"
    fi
}

mh_remote_exec() {
    local script="$1"
    shift

    local cmd="bash $(mh_remote_path "$script")"
    local arg

    for arg in "$@"; do
        cmd+=" $(printf '%q' "$arg")"
    done

    mh_ssh "$cmd"
}
"""
