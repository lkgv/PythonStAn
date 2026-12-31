"""Refuse changed interpreter samples, frame inventories, or case identities."""

from __future__ import annotations

import json

import pytest
from scripts.v31.native_report import PUB
from scripts.v31.profile_context import focus, instrumented
from scripts.v31.profile_snapshot import digest, source_digest
from scripts.v31.replay_runtime import residuals, status, summarize
from scripts.v31.runtime_checks import (
    VERSIONS,
    field,
    inventories,
    load_experiment,
    reconcile,
    scope,
    seal,
    select_experiment,
)


def test_repeated_observation_and_residuals():
    data = json.loads((PUB / "cpython_profiles.json").read_text())
    prior = json.loads((PUB / "descriptor_entry.json").read_text())["results"]
    rows, changes, frames = reconcile(data, prior)
    totals = summarize(rows, changes, frames)
    assert [
        totals[f] for f in ["cases", "triggers", "pairs", "sidecar_sites", "recorded_sites"]
    ] == [160, 161, 504, 791, 1801]
    assert {c["later_key"] for c in changes} == {"__static_attributes__"}
    assert len(changes) == 3 and all(c["variable"] == "v" and not c["in_sidecar"] for c in changes)
    errors = list(residuals(prior, frames))
    assert len(errors) == 13
    misses = [r for r in errors if r["kind"] == "missing"]
    assert len(misses) == 5 and all(int(r["external_depths"]) > 0 for r in misses)
    assert sum(r["relation"] == "different caller" for r in errors) == 7
    assert sum(r["relation"] == "no observed callee" for r in errors) == 1


@pytest.mark.parametrize(
    "reason", ["repeats", "version", "profiler", "instrumentation", "keys", "sample"]
)
def test_required_provenance(reason):
    data = json.loads((PUB / "cpython_profiles.json").read_text())
    run = data["runs"][VERSIONS[-1]]
    cases = set(run["original"]["observations"])
    if reason == "instrumentation":
        data["observer"] = "changed"
    elif reason == "repeats":
        run["repeats"].pop()
    elif reason == "keys":
        cases.pop()
    elif reason == "sample":
        run["contexts"].pop(next(iter(run["contexts"])))
    else:
        run["original"][reason] = "changed"
        run["repeats"] = [digest(run["original"])] * 2
    with pytest.raises(AssertionError):
        select_experiment(data, cases, {})


def test_hashes_include_runtime_siblings_excluding_bytecode_and_sidecars(tmp_path):
    dest = tmp_path / "member.py"
    dest.write_text("a = 1")
    original = source_digest(tmp_path)
    (tmp_path / "ground_truth.json").write_text("{}")
    (tmp_path / "_spec.json").write_text("{}")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "member.pyc").write_text("other")
    assert source_digest(tmp_path) == original
    dest.write_text("a = 2")
    assert source_digest(tmp_path) != original
    (tmp_path / "twin.py").symlink_to(dest)
    with pytest.raises(AssertionError):
        source_digest(tmp_path)


@pytest.mark.parametrize("name", ["/foo.py", "../foo.py", "missing.py"])
def test_frame_files_are_relative(tmp_path, name):
    with pytest.raises(AssertionError):
        scope(tmp_path, name, "entry")


def test_compare_twice_before_storing(tmp_path):
    path = f"cpython-{VERSIONS[0]}.json"
    for i, name in enumerate(("one", "two")):
        folder = tmp_path / name
        folder.mkdir()
        dest = folder / path
        dest.write_text(json.dumps({"n": i}) + "\n")
        with pytest.raises(AssertionError):
            seal(dest)
        dest.write_text(json.dumps({"n": i}, separators=(",", ":")) + "\n")
        assert seal(dest) == dict(n=i)
    with pytest.raises(AssertionError):
        load_experiment(tmp_path)


def test_changed_instrumentation_refused():
    with pytest.raises(AssertionError):
        instrumented("def profiler(frame, event, arg): pass")


def test_details_use_only_mismatches_or_residuals():
    left = {k: dict(types="A") for k in "abcde"}
    right = {**left, "e": dict(types="B")}
    prior = {k: dict(arms=dict(connected=dict(missing=k == "a", extra=k == "c"))) for k in left}
    assert focus(left, right, prior) == set("ace")


def test_no_duplicate_coordinates():
    row = ["m", "f", "v", ["tuple"]]
    duplicate = [row, row]
    with pytest.raises(AssertionError):
        inventories(dict(types=duplicate), dict(types=digest(duplicate), sites=2))
    with pytest.raises(AssertionError):
        inventories(dict(types=[row]), dict(types=digest(duplicate), sites=1))


@pytest.mark.parametrize("which", [0, 2, 4, 5])
def test_identity_agreement_and_value_type_required(which):
    labels = ("builtins.tuple",)
    coord = ("m", "Meta.__new__", "v")
    row = [coord[1], "last", True, False, True, "builtins.tuple"]
    assert field([row], coord, labels)["iteration"] == "values"
    row[which] = False if which in (2, 4) else "other"
    with pytest.raises(AssertionError):
        field([row], coord, labels)


@pytest.mark.parametrize("key,caller", [("missing", "other"), ("extra", "f")])
def test_no_inverted_evidence(key, caller):
    with pytest.raises(AssertionError):
        status([{"caller": "f"}], key, caller)
