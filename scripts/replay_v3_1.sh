#!/usr/bin/env bash
# Offline. Python 3.12 and the project's PyYAML dependency must be installed.
set -euo pipefail
if [[ $# -gt 1 || ( $# -eq 1 && $1 != --isolated ) ]]; then
    echo 'usage: bash scripts/replay_v3_1.sh [--isolated]' >&2
    exit 2
fi
if [[ -n ${PYTHONOPTIMIZE:-} && $PYTHONOPTIMIZE != 0 ]]; then
    echo 'Replay requires assertions' >&2
    exit 2
fi
cd "$(dirname "$0")/.."
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0 PYTHONPATH="$PWD"
python -ISB scripts/v31/check_public.py
if [[ $# -eq 0 ]]; then
    python -m scripts.v31.replay_all
else
    checks=$(python -m scripts.v31.replay_all --list)
    while IFS= read -r check; do
        python -m scripts.v31.replay_all --one "$check"
    done <<<"$checks"
fi

# S2R full-build input adapter and active inference cohort
python -m scripts.s3.launch
python -m scripts.v31.s3_api
python -m scripts.s3.inference
python -m scripts.s3.report_inference

# All protected pairs, including every frozen P0 and L failure
python -m scripts.s3.anchors
python -m scripts.s3.report_anchors

# Account for selected descriptors and bounded producer clusters separately
python -m scripts.s3.cluster_accounting
