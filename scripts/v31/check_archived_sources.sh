#!/usr/bin/env bash
# Optional archived-v2 regression probes. Use an ephemeral checkout without a PASS manifest.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $# == 0 ]] || exit 2
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY
export PYTHONPATH="$PWD" PYXIS_MAX_API_BUDGET_USD=0
stage="$(mktemp -d)"
trap 'rm -rf -- "$stage"' EXIT
python -m scripts.v31.archive_probes pins > "$stage/pins"
while read -r uid url pin; do
    repo="$stage/$uid.git"
    git init --quiet --bare "$repo"
    git -C "$repo" fetch --quiet --depth=1 --no-tags "$url" "$pin"
    test "$(git -C "$repo" rev-parse FETCH_HEAD)" = "$pin"
    git -C "$repo" ls-tree -rz FETCH_HEAD > "$stage/objects"
    while IFS= read -r -d '' entry; do
        item="${entry%%$'\t'*}"
        path="${entry#*$'\t'}"
        read -r mode kind oid <<< "$item"
        [[ "$mode" == "100644" || "$mode" == "100755" ]] || continue
        [[ "$kind" == "blob" && "$path" != /* && "/$path/" != *"/../"* ]] || exit 2
        case "${path,,}" in *.py) ;; *) continue ;; esac
        mkdir -p -- "$stage/projects/project$uid/$(dirname -- "$path")"
        git -C "$repo" cat-file blob "$oid" > "$stage/projects/project$uid/$path"
    done < "$stage/objects"
done < "$stage/pins"
python -m scripts.v31.archive_probes check "$stage"
