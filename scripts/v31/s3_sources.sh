#!/usr/bin/env bash
# Materialize only the three authorized PASS revisions, without checkout filters.
set -euo pipefail
umask 077
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY
export GIT_TERMINAL_PROMPT=0
cd "$(dirname "$0")/../.."
: "${1:?pass a private staging directory}"
mkdir -p "$1"
d=$(realpath "$1")
python -ISB - <<'PY' > "$d/authorized.tsv"
import json
for row in json.load(open("benchmark/dypybench/pass_cohort.json"))["projects"]:
    if row["project_id"] in (6, 39, 40):
        assert row["origin"].startswith("https://github.com/")
        print(row["project_id"], row["origin"], row["commit"])
PY
while read -r u url pin; do
    r="$d/$u.git"
    if [[ ! -d "$r" ]]; then
        git init --quiet --bare "$r"
        git -C "$r" fetch --depth=1 --no-tags "$url" "$pin"
    fi
    test "$(git -C "$r" rev-parse FETCH_HEAD)" = "$pin"
    git -C "$r" fsck --full --no-progress
    git -C "$r" rev-parse "$pin" "$pin^{tree}" > "$d/$u.revisions"
    git -C "$r" ls-tree -rz "$pin" > "$d/$u.objects"
    cut -z -d' ' -f3- "$d/$u.objects" | cut -z -f1 | tr '\0' '\n' |
        git -C "$r" cat-file --batch > "$d/$u.batch"
done < "$d/authorized.tsv"
python -ISB scripts/v31/s3_sources.py "$d"
