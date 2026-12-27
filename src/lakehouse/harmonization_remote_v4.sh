#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/../.."

source "$HOME/.config/medharmoniq/s3.env"

if [[ -f "$HOME/.config/medharmoniq/hospital-feedback.env" ]]; then
    set -a
    source "$HOME/.config/medharmoniq/hospital-feedback.env"
    set +a
fi


export PYTHONPATH="$PWD/src"
export MEDHARMONIQ_NONINTERACTIVE=1

args=(--source "$1" --batch-id "$2" --approval-id "$3")

case "$4" in
    yes) args+=(--allow-partial);;
    no) ;;
    *) exit 2;;
esac

if [[ -n "${5:-}" ]]; then
    args+=(--attempt-id "$5")
fi

if [[ -n "${6:-}" ]]; then
    args+=(--report-sha "$6")
fi

exec "$HOME/.venvs/medharmoniq-ml/bin/python" \
    -m lakehouse.run_harmonization_v4 "${args[@]}"
