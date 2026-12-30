#!/usr/bin/env bash
# Optional Linux-only source audit, after creating the verified pilot source and dependency trees.
set -euo pipefail
umask 077
[[ $# == 4 ]] || exit 2
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
raw=$(realpath "$1")
masked=$(realpath "$2")
deps=$(realpath "$3")
dest=$(realpath -m "$4")
command -v bwrap >/dev/null
runtime=$(python -ISB -c 'import sys; assert sys.version_info[:2]==(3,12); print(sys.base_prefix)')
[[ "$runtime" != / && -x "$runtime/bin/python3" ]] || exit 2
driver=$(realpath "$(dirname "$0")/registry_probe.py")
for p in "$raw" "$masked" "$deps"; do
    [[ "$p" != / && -d "$p" ]] || exit 2
    if find "$p" -type l -print -quit | grep -q .; then exit 2; fi
done
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/masked"
cp -R "$raw"/. "$stage/masked/"
cp -R "$masked"/. "$stage/masked/"
for edition in original masked; do
    src=$raw
    if [[ $edition == masked ]]; then src=$stage/masked; fi
    for mode in base extra tests; do
        out="$dest/$edition/$mode"
        mkdir -p "$out"
        timeout -k 10s 1200s bwrap --unshare-all --die-with-parent --new-session \
            --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
            --proc /proc --dev /dev --tmpfs /tmp --clearenv \
            --setenv PATH /runtime/bin:/usr/bin:/bin --setenv HOME /tmp --setenv TZ UTC \
            --setenv PYTEST_DISABLE_PLUGIN_AUTOLOAD 1 \
            --ro-bind "$runtime" /runtime --ro-bind "$deps" /deps \
            --ro-bind "$src" /source --ro-bind "$driver" /probe.py \
            --bind "$out" /out --chdir /source /runtime/bin/python3 -ISB /probe.py "$mode"
        test -f "$out/observation.json" && test ! -L "$out/observation.json"
    done
done
