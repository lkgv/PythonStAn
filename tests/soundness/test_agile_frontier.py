"""Protect the separation between routing, trusted dispatch and outcome scoring."""

import ast
import json
from pathlib import Path

import pytest
from scripts.s3 import agile_frontier as f

from pythonstan.frontend.semantic_index_v31 import Lens


def toy(tmp_path):
    text = """
class A:
 def close(self,x=False):
  return 0
class B:
 def close(self):
  return 1
def run():
 box=B()
 value='inert-private-literal'
 return box.close()
"""
    (tmp_path / "shop.py").write_text(text)
    d = Lens(tmp_path)
    px = next(
        n
        for n in ast.walk(d.defs["shop.run"].node)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    )
    group = [
        dict(
            scope="shop.run",
            span=list(f.pos(px)),
            mode="method",
            site=81234,
            operation="method",
            cls=c,
            target=c + ".close",
            name=c + ".close",
            group="g",
            receiver="native_token",
            origin=["initial", i],
        )
        for i, c in enumerate(("shop.A", "shop.B"))
    ]
    return f.Card(d), group


def test_sanitized_prompt_and_local_order(tmp_path):
    m, r = toy(tmp_path)
    row = m.pack(6, r)
    assert row["token"] == "box"
    message = m.render(row)
    assert "inert-private-literal" not in message and "native_token" not in message
    assert "81234" not in message
    body = json.loads(message)
    assert body["assignments"] == [["shop.run", "box = B()"]]
    assert body["focus"] == "box.close()" and body["receiver"] == "box"
    assert [x["dispatch"] for x in body["candidates"]] == [
        x["target"] for x in f.ordered(row, "hash")
    ]
    assert f.ordered(row, "original")[0]["cls"] == "shop.A"
    assert f.ordered(row, "static")[0]["cls"] == "shop.B"
    job, commit = f.package(row, message)
    assert f.meter.price(job) == commit["hold"]
    assert job["max_tokens"] == 32768 and job["thinking"] is True
    assert len(job["messages"]) == 2
    assert commit["commitment"] == f.stable(f.ordered(row, "hash"))


def test_rejects_stale_and_unavailable(tmp_path):
    m, r = toy(tmp_path)
    assert m.pack(6, [dict(b, scope="tests.shop") for b in r]) is None
    assert m.pack(6, [dict(b, target="other.B.close") for b in r]) is None
    assert m.pack(6, [dict(b, span=[1, 1, 1, 1]) for b in r]) is None
    assert m.pack(6, [dict(b, target="shop.B.unrelated") for b in r]) is None
    assert m.pack(6, [dict(b, cls="vendor.X") for b in r]) is None
    with pytest.raises(AssertionError):
        m.pack(6, [r[0], dict(r[1], site=0)])
    with pytest.raises(AssertionError):
        m.pack(6, [r[1], r[1]])


def test_decoder_rejects_invalid_items():
    assert f.parse('{"picks":[]}', 1) == []
    assert f.parse('{"picks":[{"id":"C2","basis":"usage"},{"basis":"producer","id":"C1"}]}', 2) == [
        (1, "usage"),
        (0, "producer"),
    ]
    for s in (
        "{}",
        '{"picks":[],"picks":[]}',
        '{"picks":["C1"]}',
        '{"picks":[{"id":"C1","basis":"closure"}]}',
        '{"picks":[{"id":"C1","basis":"usage","edge":"arbitrary"}]}',
        '{"picks":[{"id":"C3","basis":"usage"}]}',
        '{"picks":[{"id":"C2","basis":"usage"},{"id":"C2","basis":"usage"}]}',
        '{"picks":[{"id":true,"basis":"producer"}]}',
        '{"picks":{},"extra":"ignored"}',
    ):
        assert f.parse(s, 2) is None


def test_sample_is_declustered_stable_and_stratified():
    def row(i, u, token):
        return dict(group=str(i), uid=u, scope="a.fn", kind="method", token=token, span=[i] * 4)

    data = [row(i, 6, f"t{i}") for i in range(250)] + [row(500, 39, "b"), row(501, 39, "b")]
    sample = list(f.sample(data))
    assert len(sample) == f.QUOTA["method"]
    assert len([r for r in sample if r["uid"] == 39]) == 1
    assert list(f.sample(reversed(data))) == sample
    assert not any(
        k in Path(f.__file__).read_text()
        for k in ("s3_type_scores", "agile_outcomes", "eval627", "reference_ids")
    )


def test_disentangle_selection_from_site_allocation(tmp_path):
    from scripts.s3 import agile_routing as t

    m, r = toy(tmp_path)
    source = m.pack(6, r)
    menus = {k: dict(source, group=k, uid=int(k[0])) for k in ("6a", "6b", "6c", "9a")}
    votes = {"6a": [(0, "producer"), (1, "usage")], "6b": [], "6c": None, "9a": []}
    a = t.schedule(menus, votes)
    assert a["6a"]["model"] == [0, 1] and a["6a"]["producer"] == [0]
    assert (len(a["6a"]["allocate"]), len(a["6b"]["allocate"]), len(a["6c"]["allocate"])) in (
        (1, 1, 0),
        (0, 1, 1),
        (1, 0, 1),
    )
    for arm in ("model", "static", "original", "hash", "allocate", "scatter"):
        groups = t.directions(menus, a, arm)
        assert list(groups) == [6]
        assert sum(len(x[-1]) for x in groups[6]) == 2
    assert a["9a"]["allocate"] == []
    assert all(set(a[k]) == set(t.ARMS) for k in menus)
    with pytest.raises(AssertionError):
        t.schedule(menus, dict(votes, **{"6a": [(0, "producer"), (0, "usage")]}))
