"""Reassemble the experimental full-system snapshot and verify the independent queue lock."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from scripts.s3 import agile_rule_votes as rules, agile_variants as v
from scripts.v31.fp_prepare import use
from scripts.v31.s3_tables import read

P = v.P
FILE = P / "scale3_agile_coupled.json"
TESTS = tuple(
    "tests/soundness/test_" + name + ".py"
    for name in (
        "class_alias_v31",
        "registered_paths_v31",
        "s6t_mapping",
        "s6t_operator",
        "tuple_registry_v31",
        "witness_carrier2_v31",
        "witness_split_v31",
    )
)
SOURCE = "90e2418d5892e442543fad62debadb6c8f673fa5e169fcb1d60f04a6e950e64f"
LOCK = "320967e82234b45f4590c39f1513dcc4de30faf864db5fb2a2d40590087e25e3"
LABELS = ("s6xg", "s6xm", "s6xa", "s6xz", "s6xd", "s6xe", "s6xk")
Q = "3c1d26226b7bb519339dcd18b42aba15380f7422b67673e50648764e686ac7ef"


def parent():
    return v.restore(read(v.SPEC))["s6n"]


def capture(folder, driver, stage, baseline):
    paths = {p.relative_to(folder).as_posix() for p in (folder / "pythonstan").rglob("*.py")}
    paths.update(k for k in baseline if k.startswith("tests/"))
    paths.update(TESTS)
    assert set(baseline) <= paths
    current = {k: (folder / k).read_text() for k in sorted(paths)}
    edits = {
        k: v.base.entry(baseline.get(k, ""), val)
        for k, val in current.items()
        if baseline.get(k) != val
    }
    lock = stage / "s6x/exploration.json"
    assert v.checksum(lock) == LOCK
    assert driver.name == "x951.py" and v.checksum(driver) == read(lock)["launcher"]
    data = dict(
        parent=v.checksum(v.SPEC),
        files=edits,
        source=v.source(current),
        launcher=driver.read_text(),
        lock=lock.read_text(),
        rules=v.checksum(rules.OUT),
        plan=v.checksum(P / "SCALE3_AGILE_COUPLED_PLAN.md"),
    )
    assert restore(data, baseline) == current
    use(FILE, data)


def audit(data):
    assert v.base.sha(data["lock"]) == LOCK and data["source"] == SOURCE
    assert data["parent"] == v.checksum(v.SPEC)
    assert data["plan"] == v.checksum(P / "SCALE3_AGILE_COUPLED_PLAN.md")
    assert data["rules"] == v.checksum(rules.OUT) and read(rules.OUT)["routes"] == Q
    lock = json.loads(data["lock"])
    assert lock["source"] == SOURCE
    assert lock["launcher"] == v.base.sha(data["launcher"])
    uids = rules.m.bank.UIDS
    assert set(lock["directions"]) == {str(u) for u in uids}
    assert set(lock["policy"]) == set(LABELS)
    assert lock["cells"] == [[u, "full", a] for u in uids for a in LABELS]
    for tag, policy in lock["policy"].items():
        assert len(policy) == 6 and policy[-1] == (0 if tag == "s6xk" else 64)
    return lock


def restore(data, baseline):
    audit(data)
    files = baseline.copy()
    assert set(TESTS) <= data["files"].keys()
    for k, item in data["files"].items():
        if k not in TESTS:
            v.safe(k, "s6r")
        old = files.get(k, "")
        val = v.base.study_plan.restore(old, item["edits"])
        assert v.base.entry(old, val) == item and val != old
        ast.parse(val, k)
        files[k] = val
    assert v.source(files) == SOURCE
    ast.parse(data["launcher"], "x951.py")
    return files


def extract(data, baseline, dest):
    assert not dest.exists()
    files = restore(data, baseline)
    v.extract("s6n", dest, read(v.SPEC), {"s6n": baseline})
    for f in ("n861.py", "locks/s6n/exploration.json"):
        (dest / f).unlink()
    files.update({"x951.py": data["launcher"], "locks/s6x/exploration.json": data["lock"]})
    for name, src in files.items():
        p = dest / name
        assert p.resolve().is_relative_to(dest.resolve())
        p.parent.mkdir(exist_ok=True, parents=True)
        if not p.exists() or p.read_text() != src:
            p.write_text(src)
        assert v.checksum(p) == v.base.sha(src)
    return files


def main(args):
    base = parent()
    if len(args) == 4 and args[0] == "--capture":
        capture(*map(Path, args[1:]), base)
    elif len(args) == 2 and args[0] == "--tree":
        extract(read(FILE), base, Path(args[1]))
    elif args != ["--check"]:
        raise ValueError("Use --check or --tree NEW_DIR")
    data = read(FILE)
    files = restore(data, base)
    print("s6x", len(files), len(audit(data)["cells"]), v.source(files))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main(sys.argv[1:])
