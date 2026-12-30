#!/usr/bin/env bash
# Optional public-source replay of the four fresh PyJWT observations.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $# == 0 ]] || exit 2
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY PYTHONSTAN_LLM_ENDPOINT
export PYTHONPATH="$PWD" PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 PYXIS_MAX_API_BUDGET_USD=0
command -v bwrap >/dev/null
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
stage=$(realpath "$stage")
python scripts/v31/get_sources.py pins > "$stage/pins"
read -r uid url pin tree < <(awk '$1 == 15' "$stage/pins")
[[ "$uid" == 15 ]] || exit 2
repo="$stage/15.git"
git init -q --bare "$repo"
git -C "$repo" fetch -q --depth=1 --no-tags "$url" "$pin"
test "$(git -C "$repo" rev-parse FETCH_HEAD)" = "$pin"
test "$(git -C "$repo" rev-parse 'FETCH_HEAD^{tree}')" = "$tree"
git -C "$repo" archive --format=tar "$pin" > "$stage/15.tar"
python - "$stage" <<'PY'
from pathlib import Path
import sys
import tarfile

from scripts.v31.get_sources import install, projects
from scripts.v31.native import mask

dest=Path(sys.argv[1])
with tarfile.open(dest / "15.tar") as tar:
    files=[m for m in tar if m.isfile() and m.size <= 5_242_880]
    tar.extractall(dest / "15", members=files, filter="data")
(item,)=[r for r in projects() if r["uid"]==15]
install(item,dest)
mask(15)
PY
if command -v uv >/dev/null; then
    uv pip install --python "$(command -v python)" --only-binary=:all: --no-deps \
      --target "$stage/deps" -r scripts/v31/pilot_requirements.txt
else
    python -m pip install --only-binary=:all: --no-deps \
      --target "$stage/deps" -r scripts/v31/pilot_requirements.txt
fi
bash scripts/v31/run_registry_probes.sh "$stage/15" runs/v31/masked/15 "$stage/deps" "$stage/audit"
python -m scripts.v31.replay_registry "$stage/audit"
