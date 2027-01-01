"""Design-only tests. No continuation outcomes or external access."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest
from scripts.s3 import agile_designs as d, agile_matrix as m, agile_portfolio as z


def rules():
    return {(u, k): dict(structural=[4] * 15, mixed=[2] * 18) for u in m.PROJECTS for k in d.ROLES}


def example():
    return next(iter(rules().values()))


def samples(uid=6):
    return [
        {
            "group": "g",
            "pair": "a",
            "index": 0,
            "tie": "a",
            "rank": 6,
            "original": 0,
            "x": [2] * 15,
            "uid": uid,
        },
        {
            "group": "f",
            "pair": "a",
            "index": 0,
            "tie": "b",
            "rank": 5,
            "original": 0,
            "x": [1] * 15,
            "uid": uid,
        },
        {
            "group": "b",
            "pair": "b",
            "index": 0,
            "tie": "c",
            "rank": 4,
            "original": 0,
            "x": [0] * 15,
            "uid": uid,
        },
    ]


def test_policy_seal():
    plan = d.m.read(d.DEST)
    assert len(plan["requests"]) == len({r["request"] for r in plan["requests"]}) == 108
    assert plan["extension"] == d.p.sha(d.ext.x.DEST.read_bytes())
    assert plan["portfolio"] == d.p.sha(Path(z.__file__).read_bytes())
    assert plan["producer"] == d.p.sha(Path(d.__file__).read_bytes())
    assert plan["protocol"] == d.p.sha((d.m.PUB / d.DOC).read_bytes())
    assert plan["roles"] == sorted(d.ROLES) == sorted(m.TRACKS)
    assert Counter(r["uid"] for r in plan["requests"]) == dict.fromkeys(m.PROJECTS, 12)


@pytest.mark.parametrize("bad", [None, False, True, 1.25, -17, 17, "1", [], {}])
def test_untrusted(bad):
    good = example()
    assert d.parse(json.dumps(good)) == good
    good["mixed"][3] = bad
    assert d.parse(json.dumps(good)) is None


def test_invalid():
    for text in [
        None,
        "[1]",
        "",
        "{",
        '{"structural":[],"mixed":[]}',
        "{" * 2100,
        '{"structural":null,' + json.dumps(example())[1:],
    ]:
        assert d.parse(text) is None
    for prop in (
        {"mixed": [1] * 17},
        {"other": 0},
        {"mixed": [0] * 15 + [4] * 3},
        {"structural": [1] * 16},
    ):
        assert d.parse(json.dumps(example() | prop)) is None


def test_holdout_design():
    changes = rules()
    base = z.electorate(6, changes)
    assert base["consensus"] == (4,) * 18
    assert base["consensus_static"] == (8,) * 15
    for key in d.ROLES:
        changes[6, key] = None
    assert z.electorate(6, changes) == base
    for u in m.PROJECTS:
        changes[u, "W"] = None
    assert z.electorate(6, changes)["W_mixed"] == (0,) * 18
    assert z.median([1, -3]) == -2
    assert z.median([2, 3, 0]) == 4
    assert z.median([]) == 0


def test_anonymous():
    x = d.cards(samples())
    assert set(x) == {"operations", "pairs", "candidates", "histograms"}
    assert x["operations"] == 3 and x["pairs"] == 2
    assert all(sum(group) == 3 for group in x["histograms"])
    q, r = d.job(6, "M", x)
    assert r["hold"] == d.m.price(q)
    contents = json.loads(q["messages"][1]["content"])
    assert set(contents) == {"counts", "priority", "features"}
    assert len(contents["features"]) == 18
    assert set(contents["counts"]) == set(x)


def test_static_absence():
    a = samples()
    assert z.distinct(a, 2, True) == [("g", 0), ("b", 0)]
    assert z.distinct(a, 2, False) == [("g", 0), ("f", 0)]
    assert z.distinct(a, 3, True)[-1] == ("f", 0)
    assert z.ordered(a, "remove_votes", z.electorate(6, rules()), None) == a
    with pytest.raises(ValueError):
        z.distinct(a, 4, True)
    assert z.extras({"a": [(3, "usage"), (1, "producer")]}, "a", 1) == [0, 1, 1]


def test_prefix_quota():
    options = []
    votes = {}
    for uid in m.PROJECTS:
        for c in samples(uid):
            c["group"] += str(uid)
            options.append(c)
            votes[c["group"]] = [] if c["rank"] == 6 else [(0, "usage")]
    rows = list(z.schedule(options, votes, rules()))
    assert len(rows) == 9 * 31 * 4
    for uid, name, part, choices in rows:
        assert len(choices) == len(set(choices)) == (2 * part + 3) // 4
        if name == "semantic" and part == 4:
            assert set(choices) == {("b" + str(uid), 0), ("f" + str(uid), 0)}
        if name == "allocate" and part == 4:
            assert set(choices) == {("g" + str(uid), 0), ("f" + str(uid), 0)}
