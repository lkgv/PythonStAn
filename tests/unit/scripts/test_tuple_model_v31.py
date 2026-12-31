"""Replay and tamper tests on the sealed arity comparison and explicit-default probes."""

from __future__ import annotations

from copy import deepcopy

import pytest
from scripts.v31.cost_audit import parse
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_micro import read
from scripts.v31.replay_tuple import DYNAMIC, PLAN, STEM, prepare
from scripts.v31.replay_tuple_model import scores
from scripts.v31.runtime_checks import VERSIONS
from scripts.v31.tuple_model import challenges, checked, keys, validation
from scripts.v31.tuple_observe import SOURCE


@pytest.fixture(scope="module")
def study():
    plan = read(PLAN)
    return plan, read("tuple_model"), list(prepare(plan, read(STEM))), parse()


def test_reversed_flag_names_preserve_the_answer_order():
    assert list(keys(("z", "a")))[1] == (("a", True), ("z", False))


@pytest.mark.parametrize(
    "raw",
    [
        "null",
        "",
        '{"pair":["a","b"],"widths":[true,2,2,3]}',
        '{"pair":["a","b"],"widths":[0,0,0,0],"widths":[1,1,1,1]}',
    ],
)
def test_invalid_is_no_proposal(raw):
    assert checked(raw, ("a", "b")) == dict(pair=[], widths=[])


def test_cheap_rule_covers_all_accepted_results(study):
    reports, rows = scores(*study)
    assert len(reports) == sum(r["agreement"] for r in reports) == 5
    assert len(rows) == 20
    assert sum(r["proposed"] for r in reports) == 19
    assert all(r["width"] is None or r["accepted"] for r in rows)
    for name, n in [
        ("accepted", 16),
        ("static", 16),
        ("recomputed", 16),
        ("novel", 14),
        ("isolated", 13),
    ]:
        assert sum(r[name] for r in reports) == n


@pytest.mark.parametrize("field", ["accepted", "forged", "request", "widths", "pair", "short"])
def test_reject_tampered_receipts(study, field):
    plan, answers, materials, ledger = study
    changed = deepcopy(answers)
    first = next(iter(changed["answers"].values()))
    if field == "accepted":
        first["accepted"][0] = not first["accepted"][0]
    elif field == "short":
        first["accepted"].pop()
    elif field == "forged":
        changed["answers"]["extra"] = first
    elif field == "request":
        first["request"] = "0" * 64
    elif field == "widths":
        first["widths"][2] = True
    else:
        first["pair"][0] = "absent"
    with pytest.raises((ValueError, AssertionError)):
        scores(plan, changed, materials, ledger)


@pytest.mark.parametrize("v", VERSIONS)
def test_posthoc_variants_cover_all_rejections_without_invalidating_proofs(study, v):
    _, cases = scores(*study)
    out = list(validation(read(DYNAMIC), read("tuple_defaults"), study[2], cases))
    rows = [r for r in out if r["version"] == v and r["mode"] == "explicit"]
    rejected = {
        (r["name"], r["a"], r["b"]) for r in cases if not r["accepted"] and not r["abstained"]
    }
    assert len(rows) == 80 and sum(r["verified"] for r in rows) == 60
    assert sum(r["contradiction"] for r in rows) == 12
    assert rejected == {(r["name"], r["expire_time"], r["tag"]) for r in rows if r["contradiction"]}
    assert not any(r["contradiction"] and r["admitted"] for r in out)


@pytest.mark.parametrize("mode", ["hash", "move", "edit", "omit", "mislabel"])
def test_reject_invalid_concrete_receipt(mode):
    data = read("tuple_defaults")
    v = VERSIONS[0]
    section = data["repeats"][v]
    rows = section["rows"]
    if mode == "hash":
        section["hashes"][1] = "wrong"
    else:
        if mode == "move":
            rows[:2] = rows[:2][::-1]
        elif mode == "edit":
            rows[0]["width"] = 1
        elif mode == "omit":
            rows.pop()
        elif mode == "mislabel":
            rows[0]["name"] = "peekitem"
        section["hashes"] = [fingerprint(dict(source=SOURCE, version=v, rows=rows))] * 2
    with pytest.raises((AssertionError, ValueError)):
        list(challenges(data, v))
