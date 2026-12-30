#!/usr/bin/env bash
# Run pinned public Furl tests in a disconnected Linux sandbox, with no model access.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONPATH="$PWD" PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
function capture_furl() {
    local edition=$1 run=$2 runtime=$3 subject mode dest code
    mode=baseline
    if [[ $run == monitor ]]; then mode=observe; fi
    if [[ $edition == source ]]; then subject=$raw; else subject=$masked; fi
    dest=$stage/$run/$edition
    mkdir -p "$dest"
    code=0
    timeout -k 10s 1800s bwrap --unshare-all --die-with-parent --new-session \
        --ro-bind /usr /usr --ro-bind /bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 \
        --proc /proc --dev /dev --tmpfs /tmp --clearenv \
        --setenv PATH /runtime/bin:/usr/bin:/bin --setenv HOME /tmp --setenv TZ UTC \
        --ro-bind "$runtime" /runtime --ro-bind "$stage/deps" /deps \
        --ro-bind "$subject" /source --ro-bind "$PWD/scripts/v31/path_events.py" /observer/path_events.py \
        --ro-bind "$PWD/scripts/v31/path_run.py" /probe.py \
        --bind "$dest" /out --chdir /tmp /runtime/bin/python3 -ISB /probe.py "$mode" || code=$?
    if [[ $code == 17 ]]; then
        echo "Upstream test failures under $run on $edition" >&2
        failed=1
    elif [[ $code != 0 ]]; then
        return "$code"
    fi
    for name in raw outcomes; do
        test -f "$dest/$name.json" && test ! -L "$dest/$name.json"
    done
}
[[ $# == 0 ]] || exit 2
command -v bwrap >/dev/null
command -v uv >/dev/null
v312=$(python -ISB -c 'import sys; assert sys.version_info[:3]==(3,12,14);print(sys.base_prefix)')
[[ "$v312" != / && -x "$v312/bin/python3" ]] || exit 2
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
stage=$(realpath "$stage")
uv python install --no-bin --install-dir "$stage/legacy" 3.9.16
v39=
for v in "$stage"/legacy/cpython-3.9.16-*/bin/python3; do
    test -x "$v"
    v39=$(realpath "$(dirname "$v")/..")
done
[[ "$v39" == "$stage"/legacy/* && -x "$v39/bin/python3" ]] || exit 2
uv pip install --python "$(command -v python)" --only-binary=:all: --no-deps \
    --target "$stage/deps" orderedmultidict==1.0.1 six==1.17.0
bash scripts/v31/get_sources.sh --all
python -m scripts.v31.path_report --sources
raw=$PWD/inputs/projects/41
masked=$PWD/runs/v31/masked/41
failed=0
for edition in source masked; do
    capture_furl "$edition" compat "$v39"
    capture_furl "$edition" baseline "$v312"
    capture_furl "$edition" monitor "$v312"
done
python -m scripts.v31.path_validation --events "$stage/monitor"
python -m scripts.v31.path_compat --events "$stage"
echo 'Recorded observations and upstream test outcomes reproduced'
if (( failed )); then
    echo 'Upstream test failures were reproduced. See path_compatibility.csv' >&2
    exit 17
fi
