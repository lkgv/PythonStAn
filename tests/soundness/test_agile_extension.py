"""Cross-check manifests and project allocation without private fragments or responses."""

from collections import Counter
from pathlib import Path

import pytest
from scripts.s3 import agile_extension as x, agile_extension_votes as vx, agile_inner_panel as y


def test_disjoint_remainder():
    doc, items = vx.manifest()
    assert (doc["sites"], doc["candidates"], doc["excluded"]) == (3770, 15891, 360)
    assert [p["count"] for p in doc["shards"].values()] == [448] * 8 + [186]
    assert set(doc["projects"]) <= {str(u) for u in x.m.bank.UIDS}
    assert set(r["group"] for r in items).isdisjoint(
        r["group"] for r in x.m.read(x.PREVIOUS)["requests"]
    )
    assert all("messages" not in r for r in items)
    assert len(set(r["group"] for r in items)) == len(items)


def test_remove_entire_group():
    def row(tag, token):
        return dict(group=tag, uid=6, scope="m.f", kind="method", token=token, span=[1, 0, 1, 2])

    first = row("a", "self.a")
    another = row("b", "self.a")
    another["span"] = [3, 0, 3, 2]
    rest = row("c", "self.b")
    keep = x.representatives([first, another])
    assert len(keep) == 1
    assert x.split([first, another, rest], keep) == [rest]
    assert x.split([another, rest, first], keep) == [rest]
    with pytest.raises(AssertionError):
        x.split([first, another], {"c": rest})


def test_distinct_messages():
    job = {"messages": ["x"]}

    def item(k):
        return (dict(uid=6, group=k), job, {"g": k})

    assert list(y.distinct([item("a"), item("b")])) == [item("a")]
    with pytest.raises(AssertionError):
        list(y.distinct([item("a"), item("a")]))


def test_nested_commitment():
    plan = x.m.read(y.SPEC)
    assert plan["producers"] == y.dependencies()
    assert plan["system"] == x.p.sha(y.inner.SYSTEM.encode())
    assert plan["protocol"] == x.p.sha((x.m.PUB / y.DOC).read_bytes())
    assert plan["transport"] == x.p.sha(Path(x.m.__file__).read_bytes())
    assert plan["series"] == y.inner.NAME and plan["ceiling"] == x.m.bank.LIMIT
    assert plan["limit"] == x.m.MAX_OUT and plan["model"] == x.p.MODEL
    sources = plan["sources"]
    assert tuple(z["uid"] for z in sources) == x.m.bank.UIDS
    assert tuple(sum(z[k] for z in sources) for k in ("raw", "retained", "choices")) == (
        333,
        332,
        839,
    )
    rows = plan["requests"]
    assert sum(z["dispatched"] for z in sources) == len(rows) == len({r["request"] for r in rows})
    assert len(rows) == len({r["group"] for r in rows})
    assert sum(z["distinct_options"] for z in sources) == sum(z["size"] for z in rows)
    assert all(z["retained"] == z["dispatched"] + z["repeated"] for z in sources)
    assert Counter(r["uid"] for r in rows) == Counter({z["uid"]: z["dispatched"] for z in sources})
    assert all(0 < r["budget"] == min(2, r["size"]) for r in rows)
    assert all("messages" not in r for r in rows)
    assert (len(rows), sum(z["size"] for z in rows)) == (303, 793)


def test_matched_native_width():
    row = dict(
        uid=6,
        group="a",
        native=1,
        choices=[dict(cls=c, target=c + ".f", rank=3 - i, original=i) for i, c in enumerate("ABC")],
    )
    for ballot in (None, [], [(0, "producer")], [(0, "usage"), (2, "usage")]):
        a = y.decision({"a": row}, {"a": ballot})["a"]
        assert len(a["model"]) == len(a["native"]) == len(a["allocate"])
        assert a["native_first"] == [1]
        assert a["native"][:1] == ([1] if ballot else [])
        assert set(a["all"]) == {0, 1, 2}
