#!/usr/bin/env bash
# Optional in a fresh checkout. Download six pinned trees and reconstruct just the reranked solves.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONPATH="$PWD" PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
python -ISB -c 'import sys; assert sys.version_info[:2]==(3,12)'
if [[ $# == 0 ]]; then
    [[ ! -e inputs/projects && ! -e runs/v31/masked ]] || {
        echo 'For existing trees, use --local or start a fresh checkout' >&2
        exit 2
    }
    bash scripts/v31/get_sources.sh --all
elif [[ $# != 1 || "$1" != --local ]]; then
    echo 'Use no options for public sources or --local for an already staged tree' >&2
    exit 2
fi
dest=runs/v31/inheritance_rebuild
mkdir -p runs/v31
mkdir "$dest"
pub=artifacts/v31/public
python - <<'PY'
from scripts.v31.native import DEV, ROOT, mask
from scripts.v31.input_audit import pins, require, files, require_tree
for uid, expected in pins().items():
    assert uid in DEV
    require(uid, expected, files(ROOT / "inputs" / "projects" / str(uid)))
    require_tree(uid, mask(uid))
PY
python -m scripts.v31.inheritance_votes runs/v31/masked "$pub/inheritance_inputs.json" "$dest/answers.json"
cmp "$dest/answers.json" "$pub/inheritance_choices.json"
python -m scripts.v31.inheritance_trial runs/v31/masked "$pub/inheritance_inputs.json" "$dest/answers.json" "$dest/solves"
python -m scripts.v31.replay_inheritance --solves "$dest"
