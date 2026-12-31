#!/usr/bin/env bash
# Only fetch blobs for the three open development projects.
set -euo pipefail
umask 077
export GIT_TERMINAL_PROMPT=0
: "${1:?provide staging root}"
S=$(realpath "$1")
r="$S/trace-origin.git"
pin=552ae957b6228bf626aff02335549006c59f6577
if [[ ! -d "$r" ]]; then
    git init --bare --quiet "$r"
    git -C "$r" remote add origin https://github.com/lkgv/DyPyBench.git
    git -C "$r" config remote.origin.promisor true
    git -C "$r" config remote.origin.partialclonefilter blob:none
    git -C "$r" fetch --filter=blob:none --depth=1 --no-tags origin "$pin"
fi
test "$(git -C "$r" rev-parse FETCH_HEAD)" = "$pin"
for p in celery supervisor lektor; do
    dir="$S/bench/$p"
    mkdir -p "$dir"
    git -C "$r" ls-tree -rz "$pin" "benchmark_out/$p/Snapshot-A/" > "$dir/prod.objects"
    for q in "benchmark_out/$p/truth.zip" "benchmark_out/$p/audit.json" "ledgers/$p/02_dynamic_cg_and_reach_gt.json"; do
        dest="$dir/$(basename "$q")"
        git -C "$r" show "$pin:$q" > "$dest"
        test "$(git -C "$r" rev-parse "$pin:$q")" = "$(git -C "$r" hash-object "$dest")"
    done
done
