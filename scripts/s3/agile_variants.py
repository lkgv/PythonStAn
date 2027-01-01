"""Losslessly restore Study D experimental Python packages without changing active source."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from scripts.s3 import agile_snapshot as base
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_tables import read

P = base.PUB
SPEC = P / "scale3_agile_variants.json"
PARENTS = dict(s6r="s6p", s6t="s6r", s6n="s6t", s6v="s6t")
LAUNCHERS = dict(
    s6r=("s6r", "r766.py"),
    s6t=("s6t", "t815.py"),
    s6n=("s6n", "n861.py"),
    s6tl=("s6t", "tl842.py"),
    s6vl=("s6v", "vl880.py"),
)
CASES = {"s6r": 18, "s6t": 10, "s6tl": 3, "s6vl": 3, "s6n": 25}
TESTS = {
    "s6r": (),
    "s6t": (
        "family_admission",
        "registry_dispatch",
        "witness_additions",
        "witness_ctor",
        "witness_protocol",
    ),
    "s6n": ("witness_inner", "witness_nested_query"),
    "s6v": ("witness_split",),
}


def pilot():
    sources = base.validate(read(base.FILE), base.baseline())
    return {k: v for k, v in sources.items() if k not in base.LAUNCH}


def source(tree):
    return digest({k: base.sha(v) for k, v in tree.items() if k.startswith("pythonstan/")})


def test_files(tag):
    return [f"tests/soundness/test_{name}_v31.py" for name in TESTS[tag]]


def capture(roots, scratch, launch):
    all_text = {"s6p": pilot()}
    plan = {}
    for tag, parent in PARENTS.items():
        folder = roots / (tag + "-src")
        prior = all_text[parent]
        current = {
            p.relative_to(folder).as_posix(): p.read_text()
            for p in sorted((folder / "pythonstan").rglob("*.py"))
        }
        for key in (*test_files(tag), *(k for k in prior if k.startswith("tests/"))):
            current[key] = (folder / key).read_text()
        assert set(prior) <= set(current)
        edits = {
            k: base.entry(prior.get(k, ""), v) for k, v in current.items() if prior.get(k) != v
        }
        plan[tag] = dict(parent=parent, source=source(current), files=edits)
        all_text[tag] = current
    runs = {}
    for panel, (tag, name) in LAUNCHERS.items():
        path = scratch / panel / "exploration.json"
        lock = read(path)
        assert checksum(launch / name) == lock["launcher"] and lock["source"] == plan[tag]["source"]
        runs[panel] = dict(
            variant=tag,
            driver=name,
            lock=lock,
            digest=checksum(path),
            raw=path.read_text(),
            code=(launch / name).read_text(),
        )
    extra = (launch / "capture617.py").read_text()
    record = dict(
        pilot=checksum(base.FILE),
        plan=plan,
        runs=runs,
        collector=extra,
        collector_sha256=base.sha(extra),
    )
    restored = restore(record)
    assert restored == all_text
    use(SPEC, record)


def safe(k, tag):
    path = Path(k)
    assert k == path.as_posix() and ".." not in path.parts and path.suffix == ".py"
    assert k in test_files(tag) or k.startswith("pythonstan/tcb_core/")


def restore(record):
    assert record["pilot"] == checksum(base.FILE)
    assert set(record["plan"]) == set(PARENTS)
    assert set(record["runs"]) == set(LAUNCHERS)
    assert base.sha(record["collector"]) == record["collector_sha256"]
    ast.parse(record["collector"])
    data = {"s6p": pilot()}
    for tag, parent in PARENTS.items():
        v = record["plan"][tag]
        assert v["parent"] == parent
        current = dict(data[parent])
        assert set(test_files(tag)) <= set(v["files"])
        for key, item in v["files"].items():
            safe(key, tag)
            old = current.get(key, "")
            val = base.study_plan.restore(old, item["edits"])
            assert old != val and base.entry(old, val) == item
            ast.parse(val, key)
            current[key] = val
        assert source(current) == v["source"]
        data[tag] = current
    for label, (tag, driver) in LAUNCHERS.items():
        item = record["runs"][label]
        assert (item["driver"], item["variant"]) == (driver, tag)
        lock = item["lock"]
        assert lock["source"] == source(data[tag])
        assert len(lock["cells"]) == CASES[label] == len(set(map(tuple, lock["cells"])))
        assert all(
            t[0] in (6, 39, 40, 15, 17, 23, 28, 41, 46) and t[1] in ("full", "library")
            for t in lock["cells"]
        )
        assert base.sha(item["code"]) == lock["launcher"]
        assert json.loads(item["raw"]) == lock and base.sha(item["raw"]) == item["digest"]
        ast.parse(item["code"], driver)
    return data


def extract(tag, out, record, units):
    assert tag in PARENTS and not out.exists()
    out.mkdir(parents=True)
    files = units[tag].copy()
    for label, (variant, name) in LAUNCHERS.items():
        if variant == tag:
            job = record["runs"][label]
            files[name] = job["code"]
            files[f"locks/{label}/exploration.json"] = job["raw"]
    files["capture617.py"] = record["collector"]
    for extra in ("tests/__init__.py", "tests/soundness/__init__.py"):
        files[extra] = ""
    for key, val in files.items():
        path = out / key
        assert path.resolve().is_relative_to(out.resolve())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(val)
        assert checksum(path) == base.sha(val)
    stubs = {
        p.relative_to(base.ROOT).as_posix(): checksum(p)
        for p in sorted((base.ROOT / "stubs/stdlib").rglob("*.py"))
    }
    assert digest(stubs) == "473450403cc76c05607fce631914f7be5826e6a7bcdb0a9390344d86c475d3ae"
    for filename, value in stubs.items():
        path = out / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((base.ROOT / filename).read_bytes())
        assert checksum(path) == value


def main(args):
    if len(args) == 4 and args[0] == "--capture":
        capture(*map(Path, args[1:]))
        return
    record = read(SPEC)
    units = restore(record)
    for k, v in units.items():
        print(k, len(v), source(v))
    if len(args) == 3 and args[0] == "--tree":
        extract(args[1], Path(args[2]), record, units)
    elif args != ["--check"]:
        raise ValueError("Use --check or --tree NAME NEW_DIR")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main(sys.argv[1:])
