#!/usr/bin/env bash
# Reproduction entry point for a fresh directory. Only the install and import steps need a network.
set -euo pipefail
umask 077
unset DEEPSEEK_API_KEY DEPESEEK_API_KEY GEMINI_API_KEY PYTHONSTAN_LLM_API_KEY
cd "$(dirname "$0")/../.."
: "${1:?provide a private staging location}"
: "${2:?use stage, install, copy, audit or observe}"
mkdir -p "$1"
S=$(realpath "$1")
export PYTHONHASHSEED=0 PYTHONPATH="$PWD"
python -ISB -c 'import sys; assert sys.version_info[:2] == (3, 12)'
case "$2" in
stage)
    bash scripts/v31/s3_sources.sh "$S"
    bash scripts/v31/s3_archive.sh "$S"
    python -c 'from scripts.v31.native import mask; [print(mask(u)) for u in (6, 39, 40)]'
    ;;
copy)
    for rev in d f g; do
        dest="$S/observer-$rev"
        mkdir "$dest"
        cp --parents scripts/v31/{runtime_types.py,s3_probe.py,s3_isolated.sh} \
            pythonstan/clients_and_eval/runtime_identity.py "$dest/"
    done
    for rev in d f; do
        patch -s "$S/observer-$rev/scripts/v31/s3_probe.py" < artifacts/v31/public/scale3_subtest_observer.patch
    done
    patch -s "$S/observer-d/scripts/v31/s3_probe.py" < artifacts/v31/public/scale3_original_observer.patch
    ;;
install)
    mkdir "$S/deps"
    python -ISB - "$S" <<'PY'
from pathlib import Path
import json,sys
for r in json.loads(Path("artifacts/v31/public/scale3_observers.json").read_bytes()):
    pairs = [n+"=="+v for n,v,_ in r["packages"] if n not in r["local_metadata"]]
    (Path(sys.argv[1])/f'{r["uid"]}.pins').write_text("\n".join(pairs)+"\n")
PY
    for uid in 6 39 40; do
        python -m pip install --disable-pip-version-check --no-deps --no-compile \
            --target "$S/deps/$uid" -r "$S/$uid.pins"
    done
    v=3.4.0b4.dev0+g74bce90
    dist="$S/deps/39/Lektor-$v.dist-info"
    mkdir "$dist"
    printf 'Metadata-Version: 2.1\nName: Lektor\nVersion: %s\n' "$v" > "$dist/METADATA"
    sed -n '/^\[options.entry_points\]/,$p' "$S/source/39/setup.cfg" | tail -n+2 |
        sed -e 's/^console_scripts.*/[console_scripts]/' -e 's/^ *lektor /lektor /' > "$dist/entry_points.txt"
    ;;
audit)
    python - "$S" <<'PY'
import sys
import json
from pathlib import Path
from scripts.v31.s3_dependencies import FILE, check, receipt
old = json.loads(FILE.read_bytes())
check(old)
for row in old:
    new = receipt(Path(sys.argv[1]), row["uid"])
    assert row == json.loads(json.dumps(new)), ("Observer or dependency mismatch", row["uid"])
PY
    ;;
observe)
    bash scripts/v31/s3_observers.sh "$S" audit
    for uid in 6 39 40; do
        rev=d
        if [[ "$uid" == 40 ]]; then rev=g; fi
        probe="$S/observer-$rev/scripts/v31"
        for kind in monitor profile; do
            out="$S/$rev-$uid-$kind"
            test ! -e "$out"
            bash "$probe/s3_isolated.sh" "$uid" "$kind" "$S/source/$uid" "$S/deps/$uid" "$out" \
                "$probe/s3_probe.py" > "$out.log" 2>&1
        done
        python -m scripts.v31.s3_truth "$S" "$uid" "$rev"
        python -m scripts.v31.s3_base "$S" "$uid"
    done
    ;;
*) echo 'Unknown step' >&2; exit 1 ;;
esac
