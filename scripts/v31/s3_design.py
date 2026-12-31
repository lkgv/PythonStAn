"""Finite treatment manifest. Each distinct row is run in a fresh interpreter."""
from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV, ROOT
from scripts.v31.s3_schedule import CAPS
from scripts.v31.s3_solve import SCHEDULERS, filename, run, validate
from scripts.v31.s3_sources import PANEL


def matrix():
    for uid in (*PANEL, *DEV):
        for mode in ("full", "library"):
            for label in (*MAIN, "NoV"):
                yield uid, mode, label, 200
        if uid in PANEL or uid == 46:
            yield uid, "full", "Shared", 200
        if uid in PANEL:
            for mode in ("full", "library"):
                yield uid, mode, "Scan", 200
                for cap in CAPS:
                    for label in SCHEDULERS:
                        if cap != 200 or label == "Uniform":
                            yield uid, mode, label, cap


def hashes():
    files = [*sorted((ROOT / "pythonstan").rglob("*.py")),
             *sorted((ROOT / "scripts/v31").glob("*.py")),
             *sorted((ROOT / "scripts/v3").glob("*.py"))]
    # Transport packaging and two unregistered historical studies are outside S2R.
    auxiliary = {"download.py", "package.py", "fp_package_evidence.py", "fp_property_evidence.py"}
    return {str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in files
            if p.parent != ROOT / "scripts/v31" or p.name not in auxiliary}


def manifest():
    rows = list(matrix())
    assert len(rows) == len(set(rows)) == 286
    assert sum(label == "Scan" for _, _, label, _ in rows) == 6
    assert all(cap == 200 for _, _, label, cap in rows if label not in SCHEDULERS)
    assert sum(k != 200 or a == "Uniform" for uid, m, a, k in rows if m == "library") == 48
    return {":".join(map(str, item)): item for item in rows}


def lock(base, tag):
    assert tag.isidentifier()
    dest = base / tag
    use(dest / "source.json", hashes())
    use(dest / "matrix.json", manifest())
    print(tag, digest(hashes()), digest(manifest()), flush=True)


def validate_file(base, tag, item):
    uid, mode, label, k = item
    path = filename(base, tag, mode, uid, label, k)
    if not path.is_file():
        return False
    row = json.loads(path.read_bytes())
    assert (row["uid"], row["mode"], row["label"], row["k"]) == item
    validate(row)
    return True


def execute(base, tag, names):
    assert len(names) == 1
    plan = manifest()
    prior = json.loads((base / tag / "source.json").read_bytes())
    assert prior == hashes() and digest(plan) == digest(json.loads((base / tag / "matrix.json").read_bytes()))
    for name in names:
        assert prior == hashes()
        item = plan[name]
        if validate_file(base, tag, item):
            print("verified", name, flush=True)
            continue
        run(base, tag, *item)
        assert validate_file(base, tag, item)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 4:
        raise SystemExit("Use STAGING TAG lock|UID:MODE:LABEL:K")
    home, tag = Path(sys.argv[1]), sys.argv[2]
    if sys.argv[3:] == ["lock"]:
        lock(home, tag)
    else:
        execute(home, tag, sys.argv[3:])
