"""Reconstruct the exploratory non-closing pilot against the registered C engine.

The default checks the stored content and never writes into a solver checkout.
--patch prints just the pilot delta relative to C. --tree writes a new directory
with the checked Python package, standard-library stubs and both launchers.
"""

from __future__ import annotations

import ast
import json
import sys
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path

from scripts.s3 import s2r_archive, study_plan
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import ROOT
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import checksum
from scripts.v31.s3_tables import read

PLAN = PUB / "scale3_s6c_design.json"
PLAN_SHA256 = "85492a5e0584b53bdfb10d520dfe413f47c2900b9279893149fc99d291cdb430"
FILE = PUB / "scale3_agile_native_overlay.json"
CORE = "pythonstan/tcb_core/"
MODULES = ("binding", "evidence", "publication", "search", "table", "transfer", "world")
NAMES = {CORE + f"gates/witness_{name}_v31.py" for name in MODULES} | {
    CORE + n
    for n in (
        "global_base/contract_store.py",
        "global_base/incremental_solver.py",
        "options.py",
        "orchestrator.py",
    )
}
LAUNCH = {"pilot647.py", "pilot680.py"}


def sha(source):
    return sha256(source.encode()).hexdigest()


def baseline():
    raw = PLAN.read_bytes()
    if sha256(raw).hexdigest() != PLAN_SHA256:
        raise ValueError("S6C source plan changed")
    c = json.loads(raw)
    records, package = s2r_archive.load()
    assert c["study"] == "s6c" and c["base"] == digest(records)
    table, patch, revised = study_plan.render(c["edits"], records, package)
    assert sha256(patch).hexdigest() == c["patch"]
    assert digest(table) == c["sources"]
    data = package | revised
    assert {k: sha(v) for k, v in data.items()} == {
        k: h for k, h in table.items() if k.startswith("pythonstan/")
    }
    return data


def entry(old, new):
    return dict(before=sha(old) if old else None, after=sha(new), edits=study_plan.delta(old, new))


def validate(data, prior):
    assert data["anchor"] == checksum(PLAN)
    assert data["kind"] == "exploratory-no-closure-v1"
    assert set(data["files"]) == NAMES | LAUNCH
    src = dict(prior)
    for name, item in sorted(data["files"].items()):
        before = prior.get(name, "")
        after = study_plan.restore(before, item["edits"])
        assert item == entry(before, after), name
        ast.parse(after, filename=name)
        src[name] = after
    assert data["sources"] == digest({k: sha(v) for k, v in src.items() if k not in LAUNCH})
    return src


def capture(tree, paired):
    before = baseline()
    package = {
        p.relative_to(tree).as_posix(): p.read_text()
        for p in sorted((tree / "pythonstan").rglob("*.py"))
    }
    assert set(before) <= set(package)
    assert {k for k, v in package.items() if before.get(k) != v} == NAMES
    code = {k: package[k] for k in NAMES}
    code.update(
        {"pilot647.py": (tree / "pilot647.py").read_text(), "pilot680.py": paired.read_text()}
    )
    rec = dict(
        kind="exploratory-no-closure-v1",
        anchor=checksum(PLAN),
        sources=digest({k: sha(v) for k, v in package.items()}),
        files={k: entry(before.get(k, ""), code[k]) for k in sorted(code)},
    )
    validate(rec, before)
    use(FILE, rec)


def check(argv=()):
    before = baseline()
    record = read(FILE)
    src = validate(record, before)
    if list(argv) == ["--patch"]:
        for key in sorted(record["files"]):
            lines = unified_diff(
                before.get(key, "").splitlines(True),
                src[key].splitlines(True),
                "a/" + key if key in before else "/dev/null",
                "b/" + key,
            )
            sys.stdout.writelines(lines)
    elif len(argv) == 2 and argv[0] == "--tree":
        path = Path(argv[1])
        stubs = {
            p.relative_to(ROOT).as_posix(): checksum(p)
            for p in sorted((ROOT / "stubs/stdlib").rglob("*.py"))
        }
        assert digest(stubs) == "473450403cc76c05607fce631914f7be5826e6a7bcdb0a9390344d86c475d3ae"
        path.mkdir(exist_ok=False)
        for name, h in stubs.items():
            file = path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes((ROOT / name).read_bytes())
            assert checksum(file) == h
        for name, contents in src.items():
            file = path / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(contents)
            assert checksum(file) == sha(contents)
    elif argv and list(argv) != ["--check"]:
        raise ValueError("Use --check, --tree NEW_DIR or --patch")
    return record["sources"]


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    args = sys.argv[1:]
    if len(args) == 3 and args[0] == "--capture":
        capture(Path(args[1]), Path(args[2]))
        args = []
    stamp = check(args)
    if args != ["--patch"]:
        print("Checked pilot", len(NAMES), "modules and", len(LAUNCH), "drivers", stamp)
