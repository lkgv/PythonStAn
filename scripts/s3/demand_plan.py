"""Reconstruct the final bounded demand-search overlay before any project solve."""

from __future__ import annotations

import re
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from scripts.s3 import (
    demand_overlay,
    sprint_plan,
    sprint_qa,
    study_launch,
    study_plan,
    study_qa,
    trial_matrix as trial,
    trial_plan,
    trial_trigger,
)
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import ROOT
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import MANIFEST, checksum, frozen
from scripts.v31.s3_tables import read

DESIGN = PUB / "scale3_s6d_design.json"
PROTOCOL = PUB / "SCALE3_STUDY_D_PROTOCOL.md"
PATCH = PUB / "scale3_s6d.patch"
QA = PUB / "scale3_s6d_qa.json"
OPTION = "pythonstan/tcb_core/options.py"
GATES = "pythonstan/tcb_core/gates/"
PROPERTY = GATES + "property_call_v31.py"
STORE = "pythonstan/tcb_core/global_base/contract_store.py"
PHASE = "scripts/v31/fp_property_trial.py"
PHASE_SHA = "2364c4589c0918a4069c63116746be0857cbeba3bc1138c789f7975f10cc7d16"
CHANGED = {OPTION, PROPERTY, STORE, PHASE, GATES + "fixpoint_v31.py"}
MODULES = (
    "bound",
    "component",
    "copy",
    "descriptor",
    "dispatch",
    "entry",
    "factory",
    "field",
    "frontier",
    "getter",
    "instances",
    "literals",
    "namespace",
    "packing",
    "registry",
    "routes",
    "shape",
    "slots",
    "super",
)
TESTS = (
    "bound",
    "carriers",
    "component",
    "copy",
    "demand",
    "entry",
    "factory",
    "frontier",
    "getter",
    "instances",
    "namespace",
    "packing",
    "registry",
    "shape",
    "slots",
    "super",
    "unbound",
    "observer",
)
SOURCE = "39bd538724d3d9de100bf051beb315e8f091c4e1cbb9ab23c4256a912e14ed20"
QUORUM = "617d274c75bfbbda459345f49d3a1ae61b1a4a5d20bb55eddf5206c1ae657be0"


@contextmanager
def option_allowed():
    original = study_plan.allowed

    def allowed(key):
        if key not in (OPTION, PHASE):
            original(key)

    with patch.object(study_plan, "allowed", allowed):
        yield


def changed():
    new = {GATES + "demand_" + k + "_v31.py" for k in MODULES}
    tests = {"tests/soundness/test_s6d_" + k + ".py" for k in TESTS}
    return new, tests


def common(prior):
    trigger = trial_trigger.validate()
    assert trigger["veto_condition_failed"] and digest(trigger) == QUORUM
    assert prior["study"] == "s6c" and prior["sources"] != SOURCE
    variants = {tag: trial.selected(tag) for tag in trial.OFFLINE}
    assert [len(v) for v in variants.values()] == [36, 9, 9, 18]
    assert set(trial.main.IDS) == {int(u) for u in prior["inputs"]} and len(prior["inputs"]) == 9
    return dict(
        study="s6d",
        sources=SOURCE,
        api_calls=0,
        budget=0,
        treatments=variants,
        protocol=checksum(PROTOCOL),
        prior=digest(prior),
        inputs=prior["inputs"],
        veto_quorum=QUORUM,
        adapters=demand_overlay.adapters(),
        base=prior["base"],
        request_lock=prior["request_lock"],
        answers=prior["answers"],
        decisions={tag: checksum(trial_plan.source(tag)[0]) for tag in trial.OFFLINE},
        strata=prior["strata"],
        summaries=prior["summaries"],
        skipped_archives=sprint_qa.EXTERNAL,
    )


def validate_tree(prior, signed, sources):
    new, tests = changed()
    original, _ = study_plan.generate(prior["edits"], read(MANIFEST))
    assert original.keys() <= sources.keys() and sources.keys() - original.keys() == new
    assert {p for p in original if original[p] != sources[p]} == CHANGED
    assert len(sources) == 643 and digest(sources) == signed["sources"] == SOURCE
    edits = signed["edits"]
    assert set(edits) == set(prior["edits"]) | new | tests | CHANGED
    for name, record in prior["edits"].items():
        if name not in CHANGED:
            assert edits[name] == record
    for name in new | tests:
        assert edits[name]["before"] is None
    for name in new | CHANGED:
        old = (ROOT / name).read_text() if name not in new else ""
        code = study_plan.restore(old, edits[name]["edits"])
        assert not re.search(
            r"(?i)\b(?:supervisor|lektor|celery|arrow|pyjwt|diskcache|wtforms|mezzanine|furl)\b",
            code,
        )
        assert "untrusted_llm" not in code


def logs_ok(results, logs):
    assert set(logs) == {"regression", "lint", "focused", "ruff", "first", "second", "targeted"}
    sprint_plan.validate_logs(results, logs)
    focused = logs["focused"].splitlines()[-1]
    assert re.fullmatch(r"(\d+) passed in [\d.]+s.*", focused)
    assert int(focused.split()[0]) == int(results["tests"].split()[0]) - 5900 >= 270
    assert int(results["boundary"].split()[1]) >= 673
    assert "All checks passed!" in logs["ruff"] and "37 files already formatted" in logs["ruff"]
    assert logs["first"].count("[TCB_CC_EXCEEDED]") == 11
    assert logs["first"].count("[GLOB001]") == 1
    assert logs["second"].count("[TCB_CC_EXCEEDED]") == 4
    assert "PASSED: 26 file(s)" in logs["targeted"]
    for text in logs.values():
        assert not re.search(
            r"/(?:tmp|workspace)/|sk-[A-Za-z0-9_-]{24,}|Bearer |api_key", text, re.I
        )


def modifications(src, sources, anchor):
    # The only script change is a pinned, read-only descriptor assertion.
    assert sources[PHASE] == checksum(src / PHASE) == PHASE_SHA
    core = {**sources, PHASE: anchor[PHASE]}
    changes = study_plan.modifications(src, core, anchor)
    changes[PHASE] = dict(
        before=anchor[PHASE],
        after=PHASE_SHA,
        edits=study_plan.delta((ROOT / PHASE).read_text(), (src / PHASE).read_text()),
    )
    return dict(sorted(changes.items()))


def generate(changes, anchor):
    sources, raw = study_plan.generate(changes, anchor)
    assert changes[PHASE]["after"] == PHASE_SHA
    sources[PHASE] = PHASE_SHA
    return sources, raw


def materialize(spec, prior):
    with option_allowed():
        sources, image = generate(spec["edits"], read(MANIFEST))
        assert checksum(PATCH) == spec["patch"] and PATCH.read_bytes() == image
        study_qa.apply_to_base(spec, PATCH)
    validate_tree(prior, spec, sources)
    return sources


def seal(base, src, test, boundary, focus, ruff):
    prior = sprint_plan.check()
    assert read(base / "s6c/calibration.json") == prior
    assert src.resolve() == (ROOT / "runs/fixpoint/s6d-src").resolve()
    for tag in trial.OFFLINE:
        assert not list((base / tag).glob("*/*/*_200.json"))
        assert not list((base / (tag + "_execution")).glob("*"))
    assert all(prior["inputs"][str(u)] == study_launch.files(base, u) for u in trial.main.IDS)
    assert sprint_qa.unchanged(src) == read(sprint_plan.QA)["first"]["code"]
    assert all(checksum(src / "scripts/s3" / k) == v for k, v in demand_overlay.adapters().items())
    assert trial_trigger.build(base) == read(trial_trigger.FILE)
    sources = read(base / "s6dbuild/source.json")
    assert all(checksum(src / k) == v for k, v in sources.items())
    anchor = read(MANIFEST)
    with option_allowed():
        changes = modifications(src, sources, anchor)
        restored, raw = generate(changes, anchor)
        assert restored == sources
    logs = dict(
        regression=test.read_text(),
        lint=boundary.read_text(),
        focused=focus.read_text(),
        ruff=ruff.read_text(),
        first=(base / "lint507.log").read_text(),
        second=(base / "lint518.log").read_text(),
        targeted=(base / "lint574.log").read_text(),
    )
    results = dict(
        tests=logs["regression"].splitlines()[-1],
        test_log=checksum(test),
        boundary=logs["lint"].splitlines()[-1],
        lint_log=checksum(boundary),
    )
    logs_ok(results, logs)
    if not PATCH.exists():
        PATCH.write_bytes(raw)
    spec = dict(
        **common(prior), patch=checksum(PATCH), edits=changes, regression=results, qa=digest(logs)
    )
    assert materialize(spec, prior) == sources
    use(QA, logs)
    use(DESIGN, spec)


def check():
    prior = sprint_plan.check()
    spec = read(DESIGN)
    assert all(digest(spec[k]) == digest(v) for k, v in common(prior).items())
    materialize(spec, prior)
    logs = read(QA)
    assert digest(logs) == spec["qa"]
    logs_ok(spec["regression"], logs)
    print(
        "s6d",
        sum(len(cells) for cells in spec["treatments"].values()),
        "solves, 0 new calls",
        digest(spec),
    )
    return spec


def confirm():
    spec = check()
    cases = [trial_plan.verify(tag) for tag in trial.OFFLINE]
    assert all(rec["api_calls"] == rec["budget"] == 0 and rec["sources"] == SOURCE for rec in cases)
    assert all(rec["adapters"] == spec["adapters"] for rec in cases)
    assert all(rec["treatments"] == spec["treatments"][rec["study"]] for rec in cases)
    assert all(rec["decision_input"] == spec["decisions"][rec["study"]] for rec in cases)
    assert all(rec["source_design"] == checksum(DESIGN) for rec in cases)
    print("All four disjoint condition locks", digest(cases))


if __name__ == "__main__":
    if not __debug__:
        raise ValueError("Run with assertions")
    frozen()
    args = sys.argv[1:]
    if args and args[0] == "--seal":
        assert len(args) == 7
        seal(*map(Path, args[1:]))
        check()
    elif not args:
        confirm()
    else:
        raise ValueError("Use --seal BASE SRC PYTEST LINT FOCUSED RUFF or no arguments")
