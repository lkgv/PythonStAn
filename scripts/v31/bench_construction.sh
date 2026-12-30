#!/usr/bin/env bash
# Compare two trusted local source revisions. Input is a directory of six masked trees.
# Each replica starts a fresh CPython process. No fetch or model call is performed.
set -euo pipefail
umask 077
[[ $# == 5 && $5 =~ ^(0|1)$ ]] || exit 2
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
original=$(realpath "$1")
snapshot=$(realpath "$2")
masked=$(realpath "$3")
dest=$(realpath -m "$4")
lane=$5
driver=$(realpath "$(dirname "$0")/construction_bench.py")
ids=(15 17 23 28 41 46)
mkdir -p "$dest"
for rep in 0 1 2; do
    for index in "$lane" "$((lane + 2))" "$((lane + 4))"; do
        uid=${ids[index]}
        labels=(original snapshot)
        if (( (index + rep) % 2 )); then labels=(snapshot original); fi
        for arm in "${labels[@]}"; do
            if [[ "$arm" == original ]]; then root="$original"; else root="$snapshot"; fi
            PYTHONPATH="$root" python -P "$driver" "$masked/$uid" "$dest" "$uid" "$rep" "$arm"
        done
    done
done
