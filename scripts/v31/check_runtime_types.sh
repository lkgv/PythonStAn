#!/usr/bin/env bash
# Optional independent capture. Requires CPython 3.12 on Linux with bwrap.
# Keep observations in an explicitly requested, new private directory.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
study=runtime_types
subjects=(15 28 17 23 41 46)
packs=(pilot anchor)
if [[ "${1-}" == "--identity" ]]; then
    shift
    study=identity_probe
    subjects=(46)
    packs=(anchor)
elif [[ "${1-}" == "--identity-all" ]]; then
    shift
    study=runtime_identity_probe
elif [[ "${1-}" == "--positions" ]]; then
    shift
    study=runtime_positions
elif [[ "${1-}" == "--locales" ]]; then
    shift
    study=locale_probe
    subjects=(23)
    packs=(anchor)
fi
[[ $# == 1 ]] || { echo 'Pass a new destination directory' >&2; exit 2; }
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONPATH="$PWD" PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
for cmd in git bwrap timeout; do command -v "$cmd" >/dev/null; done
python -ISB -c 'import sys; assert sys.version_info[:2]==(3,12)'
mkdir -- "$1"
dest=$(realpath "$1")
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
stage=$(realpath "$stage")
python scripts/v31/get_sources.py pins --all > "$stage/pins"
while read -r uid url pin tree; do
    [[ "$uid" =~ ^(15|17|23|28|41|46)$ ]] || exit 2
    repo="$stage/$uid.git"
    git init -q --bare "$repo"
    git -C "$repo" fetch -q --depth=1 --no-tags "$url" "$pin"
    test "$(git -C "$repo" rev-parse FETCH_HEAD)" = "$pin"
    test "$(git -C "$repo" rev-parse 'FETCH_HEAD^{tree}')" = "$tree"
    git -C "$repo" archive --format=tar "$pin" > "$stage/$uid.tar"
done < "$stage/pins"
python -m scripts.v31.type_fixtures "$stage" artifacts/v31/public/fixture_assets.json
for group in "${packs[@]}"; do
    req="scripts/v31/$group"_requirements.txt
    if command -v uv >/dev/null; then
        uv pip install --python "$(command -v python)" --only-binary=:all: --no-deps \
             --target "$stage/$group" -r "$req"
    else
        python -m pip install --only-binary=:all: --no-deps --target "$stage/$group" -r "$req"
    fi
done
for uid in "${subjects[@]}"; do
    case "$uid" in
        15|17|28) deps=pilot;;
        *) deps=anchor;;
    esac
    for kind in profile monitor; do
        target="$dest/$uid-$kind"
        bash "scripts/v31/$study.sh" "$uid" "$kind" "$stage/$uid" \
            "$stage/$deps" "$target" "$PWD/scripts/v31/$study.py" >"$target.log" 2>&1
        tail -n1 "$target.log"
    done
done
case "$study" in
    identity_probe) python -m scripts.v31.replay_identity --capture "$dest";;
    runtime_positions) python -m scripts.v31.replay_positions --capture "$dest" "$stage";;
    locale_probe) python -m scripts.v31.replay_locales --capture "$dest";;
    runtime_identity_probe) python -m scripts.v31.check_identity_all "$dest";;
    runtime_types) python -m scripts.v31.replay_type_witness --capture "$dest";;
esac
