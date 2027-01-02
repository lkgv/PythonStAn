"""Reconstruct either exploratory source tree in memory and verify its offline lock."""
from __future__ import annotations

import ast
import re
import sys
from difflib import SequenceMatcher, unified_diff
from hashlib import sha256
from pathlib import Path

from scripts.s3.study_launch import STUDIES, adapters, files, selected
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import ROOT
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import MANIFEST, MATRIX, checksum, frozen
from scripts.v31.s3_tables import UIDS, read

PROTOCOL = PUB / "SCALE3_FOLLOWUP_PROTOCOL.md"
ALLOWED = ("pythonstan/clients_and_eval/", "pythonstan/tcb_core/gates/",
           "tests/soundness/", "pythonstan/tcb_core/global_base/contract_store.py")


def paths(tag):
    assert tag in STUDIES
    return PUB / f"scale3_{tag}_design.json", PUB / f"scale3_{tag}.patch"


def delta(old, new):
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    return [[i, j, "".join(b[u:v])] for t, i, j, u, v in SequenceMatcher(
        None, a, b, autojunk=False).get_opcodes() if t != "equal"]


def restore(old, edits):
    lines = old.splitlines(keepends=True)
    out, pos = [], 0
    for start, end, value in edits:
        assert pos <= start <= end <= len(lines)
        out.extend(lines[pos:start])
        out.append(value)
        pos = end
    new = "".join(out + lines[pos:])
    assert new != old and new.endswith("\n")
    return new


def allowed(name):
    assert ".." not in Path(name).parts and name.endswith(".py")
    assert name.startswith(ALLOWED[:-1]) or name == ALLOWED[-1]


def modifications(src, sources, anchor):
    assert anchor.keys() <= sources.keys()
    changed = {k for k, v in sources.items() if anchor.get(k) != v}
    assert changed and all(k.startswith("pythonstan/") for k in changed)
    added = {str(p.relative_to(src)) for p in (src / "tests/soundness").glob("test_*.py")
             if not (ROOT / p.relative_to(src)).exists()}
    assert added
    result = {}
    for name in sorted(changed | added):
        allowed(name)
        before = (ROOT / name).read_text() if (ROOT / name).exists() else ""
        after = (src / name).read_text()
        if name in sources:
            assert sha256(after.encode()).hexdigest() == sources[name]
        else:
            assert not before
        result[name] = dict(before=sha256(before.encode()).hexdigest() if before else None,
                            after=sha256(after.encode()).hexdigest(), edits=delta(before, after))
    return result


def generate(changes, anchor):
    originals = {}
    for name in sorted(changes):
        allowed(name)
        path = ROOT / name
        if path.exists():
            originals[name] = path.read_text()
    updates, patch, _ = render(changes, anchor, originals)
    return updates, patch


def render(changes, anchor, originals):
    """Check the edit stream once and return the patch and changed package files."""
    updates, lines, revised = dict(anchor), [], {}
    for name, rec in sorted(changes.items()):
        allowed(name)
        old = originals.get(name, "")
        assert rec["before"] == (sha256(old.encode()).hexdigest() if old else None)
        new = restore(old, rec["edits"])
        assert sha256(new.encode()).hexdigest() == rec["after"]
        ast.parse(new, filename=name)
        if name.startswith("pythonstan/"):
            updates[name] = rec["after"]
            revised[name] = new
        lines.extend(unified_diff(old.splitlines(True), new.splitlines(True),
                                  "a/" + name if old else "/dev/null", "b/" + name))
    patch = "".join(line if line != " \n" else "\n" for line in lines)
    return updates, patch.encode(), revised


def results(test, boundary):
    summary = test.read_text().splitlines()[-1]
    ok = re.fullmatch(r"(\d+) passed, (\d+) skipped in [\d.]+s.*", summary)
    assert ok and int(ok[1]) > 5600 and int(ok[2]) == 2, summary
    check = boundary.read_text().strip().splitlines()[-1]
    assert "PASS" in check, check
    return dict(tests=summary, test_log=checksum(test), boundary=check, lint_log=checksum(boundary))


def preconditions():
    return dict(protocol=checksum(PROTOCOL), matrix=MATRIX, adapters=adapters(),
                base=digest(read(MANIFEST)), answers=checksum(PUB / "scale3_decision_log.json"),
                request_lock=checksum(PUB / "scale3_request_lock.json"))


def seal(base, tag, src, test, boundary):
    receipt, patch = paths(tag)
    assert not list((base / tag).glob("*/*/*.json"))
    assert digest(read(base / tag / "matrix.json")) == MATRIX
    sources = read(base / tag / "source.json")
    changes = modifications(src, sources, read(MANIFEST))
    updated, data = generate(changes, read(MANIFEST))
    assert sources == updated and all(checksum(src / k) == v for k, v in sources.items())
    assert all(checksum(src / "scripts/s3" / name) == h for name, h in adapters().items())
    if not patch.exists():
        patch.write_bytes(data)
    assert patch.read_bytes() == data
    signed = dict(study=tag, treatments=selected(tag), patch=checksum(patch), edits=changes,
                  sources=digest(sources), inputs={str(uid): files(base, uid) for uid in UIDS},
                  regression=results(test, boundary), **preconditions())
    use(receipt, signed)
    use(base / tag / "calibration.json", signed)


def check(tag):
    receipt, patch = paths(tag)
    signed = read(receipt)
    assert signed["study"] == tag and digest(signed["treatments"]) == digest(selected(tag))
    assert all(signed[k] == v for k, v in preconditions().items())
    assert sorted(signed["inputs"]) == sorted(map(str, UIDS))
    assert signed["patch"] == checksum(patch)
    sources, data = generate(signed["edits"], read(MANIFEST))
    assert patch.read_bytes() == data and digest(sources) == signed["sources"]
    assert "PASS" in signed["regression"]["boundary"] and "passed" in signed["regression"]["tests"]
    if tag == "s6b":
        earlier = read(paths("s6a")[0])
        assert signed["inputs"] == earlier["inputs"]
        assert all(signed["edits"].get(k) == v for k, v in earlier["edits"].items())
    print(tag, len(signed["treatments"]), "cells", len(sources), "sources", digest(sources))
    return signed


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    args = sys.argv[1:]
    frozen()
    if len(args) == 6 and args[0] == "--seal":
        seal(Path(args[1]), args[2], Path(args[3]), Path(args[4]), Path(args[5]))
        check(args[2])
    elif args and all(k in STUDIES for k in args):
        for which in args:
            check(which)
    else:
        raise SystemExit("Use --seal STAGING STUDY TREE TEST_LOG LINT_LOG or a list of studies")
