#!/usr/bin/env bash
# Optional. Fetch pinned public projects and Python test wheels on Linux.
# Execute their tests inside private, disconnected namespaces, without any workspace mount.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $# == 0 ]] || exit 2
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONPATH="$PWD" PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
command -v bwrap >/dev/null
runtime=$(python -ISB -c 'import sys; assert sys.version_info[:2]==(3,12); print(sys.base_prefix)')
[[ "$runtime" != / && -x "$runtime/bin/python3" ]] || exit 2
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
stage=$(realpath "$stage")
mkdir "$stage/events"
python scripts/v31/get_sources.py pins > "$stage/pins"
while read -r uid url pin tree; do
    [[ "$uid" =~ ^(15|17|28)$ ]] || exit 2
    repo="$stage/$uid.git"
    git init -q --bare "$repo"
    git -C "$repo" fetch -q --depth=1 --no-tags "$url" "$pin"
    test "$(git -C "$repo" rev-parse FETCH_HEAD)" = "$pin"
    test "$(git -C "$repo" rev-parse 'FETCH_HEAD^{tree}')" = "$tree"
    git -C "$repo" archive --format=tar "$pin" > "$stage/$uid.tar"
done < "$stage/pins"
python -m scripts.v31.pilot_extract "$stage"
if command -v uv >/dev/null; then
    uv pip install --python "$(command -v python)" --only-binary=:all: --no-deps \
      --target "$stage/deps" -r scripts/v31/pilot_requirements.txt
else
    python -m pip install --only-binary=:all: --no-deps \
      --target "$stage/deps" -r scripts/v31/pilot_requirements.txt
fi
for uid in 15 28 17; do
    dest="$stage/events/$uid"
    mkdir "$dest"
    # Read-only source, empty environment and no network or workspace mount.
    timeout -k 10s 3600s bwrap --unshare-all --die-with-parent --new-session \
        --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
        --proc /proc --dev /dev --tmpfs /tmp --clearenv \
        --setenv PATH /runtime/bin:/usr/bin:/bin --setenv HOME /tmp --setenv TZ UTC \
        --ro-bind "$runtime" /runtime --ro-bind "$stage/deps" /deps \
        --ro-bind "$stage/$uid" /source --ro-bind "$PWD/scripts/v31/pilot_events.py" /probe.py \
        --bind "$dest" /out --chdir /tmp /runtime/bin/python3 -ISB /probe.py "$uid"
    test -f "$dest/evidence.json" && test ! -L "$dest/evidence.json"
done
python -m scripts.v31.pilot_sites --events "$stage/events"
