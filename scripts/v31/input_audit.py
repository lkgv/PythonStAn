"""Lock every masked Python file, including tests, independently of the production index."""

from __future__ import annotations

import json
import sys
from hashlib import sha256
from pathlib import Path

from scripts.v31.get_sources import projects
from scripts.v31.native import DEV, ROOT, mask, write
from scripts.v31.native_report import PUB, fingerprint

RECEIPT = PUB / "masked_inputs.json"


def files(path):
    if not path.is_dir() or path.is_symlink():
        raise ValueError("Missing or symlinked project")
    rows = {}
    for leaf in path.rglob("*"):
        if leaf.is_symlink():
            raise ValueError("Symlinks cannot identify native inputs")
        if leaf.is_file() and leaf.suffix == ".py":
            rows[leaf.relative_to(path).as_posix()] = sha256(leaf.read_bytes()).hexdigest()
    if not rows:
        raise ValueError("Empty Python input")
    return rows


def require(uid, expected, current):
    missing = set(expected) - current.keys()
    extra = set(current) - expected.keys()
    changed = {f for f in expected.keys() & current.keys() if expected[f] != current[f]}
    if missing or extra or changed:
        raise ValueError(
            f"{uid} input mismatch, missing={sorted(missing)} extra={sorted(extra)} changed={sorted(changed)}"
        )


def pins():
    raw = {
        x["uid"]: {k: v for k, v in x["files"].items() if k.endswith(".py")}
        for x in projects(include_anchors=True)
    }
    assert set(raw) == set(DEV)
    return raw


def inspect_pair(source, trial):
    expected = pins()
    out = {}
    for uid in DEV:
        before = files(source / str(uid))
        require(uid, expected[uid], before)
        after = files(trial / str(uid)) if trial else files(mask(uid))
        if before.keys() != after.keys():
            raise ValueError(f"{uid} different populations before and after masking")
        out[str(uid)] = dict(original=fingerprint(before), masked=fingerprint(after), files=after)
        print(uid, len(after), "files", out[str(uid)]["masked"][:16], flush=True)
    return out


def verify(data):
    raw = pins()
    assert set(data) == set(map(str, DEV))
    for uid in DEV:
        group = data[str(uid)]
        assert group["files"].keys() == raw[uid].keys()
        assert group["original"] == fingerprint(raw[uid])
        assert group["masked"] == fingerprint(group["files"])
        assert all(len(bytes.fromhex(v)) == 32 for v in group["files"].values())
    print(
        sum(len(s) for s in raw.values()),
        "masked file digests reconciled with the source manifests",
    )


def require_tree(uid, path, receipt=RECEIPT):
    key = json.loads(receipt.read_text())[str(uid)]
    require(uid, key["files"], files(path))


def run(args):
    if not __debug__:
        raise SystemExit("Assertions required")
    if len(args) == 5 and args[0] == "record":
        dest, source, first, clone = map(Path, args[1:])
        expected = inspect_pair(source, first)
        assert expected == inspect_pair(clone / "inputs/projects", clone / "runs/v31/masked")
        verify(expected)
        write(dest, expected)
        return
    if args not in ([], ["--sources"]):
        raise SystemExit("Optional --sources or record output raw masked independent_checkout")
    data = json.loads(RECEIPT.read_text())
    verify(data)
    if args:
        assert data == inspect_pair(ROOT / "inputs/projects", None)


if __name__ == "__main__":
    run(sys.argv[1:])
