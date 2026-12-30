#!/bin/bash
set -euo pipefail
out=$(realpath -m "${1:?Provide an output directory}")
poto=$(realpath "${2:?Provide a clean checkout of the upstream PoTo artifact}")
scripts=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir -p "$out"
cohort=/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs
expected_commit=c9dab43c90cb6c8a3a5e1afa76e3be2bf9919b91
source_hash=207f20f1500cd74c253bb4aa746c50c74ada6fb27941b25d1cd44bd7e9ec1aec
[[ "$(git -C "$poto" rev-parse HEAD)" == "$expected_commit" ]]
[[ -z "$(git -C "$poto" status --porcelain -- pt_engine poto.py infer.py infer_shallow_type.py)" ]]
printf '%s  %s\n' "$source_hash" "$cohort/projects/project48/pickledb.py" | sha256sum --check --status
timeout -k 3 45 docker run --pull=never --rm --network none --read-only \
    --tmpfs /scratch:rw,nosuid,nodev,noexec,size=64m,mode=1777 \
    --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges \
    --cpus 1 --memory 1g --memory-swap 1g --pids-limit 64 \
    -w /scratch \
    --env PYTHONDONTWRITEBYTECODE=1 --env PYTHONHASHSEED=0 --env PYTHONUNBUFFERED=1 \
    --mount "type=bind,source=$cohort/projects/project48/pickledb.py,target=/input/pickledb.py,readonly" \
    --mount "type=bind,source=$poto/pt_engine,target=/poto/pt_engine,readonly" \
    --mount "type=bind,source=$poto/poto.py,target=/poto/poto.py,readonly" \
    --mount "type=bind,source=$poto/infer.py,target=/poto/infer.py,readonly" \
    --mount "type=bind,source=$poto/infer_shallow_type.py,target=/poto/infer_shallow_type.py,readonly" \
    --mount "type=bind,source=$scripts/run_poto_p48.py,target=/poto/run_poto_p48.py,readonly" \
    --entrypoint python ghcr.io/saltudelft/type4py@sha256:eedf93249cb7a621c664ec984fd1a327d406fd0d47088e65f2fdaacfa7e5edf4 \
    /poto/run_poto_p48.py > "$out/stdout.txt" 2> "$out/stderr.txt"
