"""Safe decoding, paired presentations, static independence and public reconstruction."""

import ast
import json
from copy import deepcopy

import pytest
from scripts.s3 import agile_paired as d, agile_paired_controls as ctrl, agile_paired_votes as paid
from scripts.v31.s3_tables import read

c = d.card


def test_commitment():
    plan = d.verify()
    assert len(plan["aliases"]) == 5963
    assert set(plan["blocks"]) == {d.name(i) for i in range(len(plan["blocks"]))}
    assert sum(t["count"] for t in plan["blocks"].values()) == plan["pairs"] * 2 <= 11926
    assert all(1 <= v["count"] <= 400 for v in plan["blocks"].values())
    for k in plan["blocks"]:
        stamp, rows = paid.plan(k)
        assert stamp == plan["blocks"][k]["plan"] and rows
    with pytest.raises(ValueError):
        paid.plan("origin")


def test_catalog_mutations(tmp_path):
    doc = read(d.c.FILE)
    assert d.c.verify(doc)[-1]["choices"] == "43652"
    broken = deepcopy(doc)
    broken["code"]["emit_catalog.py"] += "\n"
    with pytest.raises(AssertionError):
        d.c.verify(broken)
    q = tmp_path / "sealed"
    q.mkdir()
    (tmp_path / "other").write_text("xyz")
    (q / "alias").symlink_to(tmp_path / "other")
    for name in ["alias", "../other"]:
        with pytest.raises(ValueError):
            d.c.guarded(q, name)
    with pytest.raises(ValueError):
        d.c.select(tmp_path, 0, {})


def test_minimal_role_and_mask():
    node = ast.parse("""
class T(Base):
    def call(self, obj: Hidden, code='hidden') -> Hidden:
        # private comment
        self.thing = obj
        obj.enable()
        return obj.activate(code, "sensitive")
""")
    sc = c.Visible([("m", node)])
    fn = node.body[0].body[0]
    call = fn.body[-1].value
    focus = dict(
        scope="m.T.call",
        span=list(c.pos(call)),
        operation="method",
        action="call",
        member="activate",
    )
    info = sc.context(focus)
    assert info["receiver"] == "obj" and info["member_uses"] == ["activate", "enable"]
    body = sc.member(dict(target="m.T.call", declaration=list(c.pos(fn)), binding="bound"))
    for s in ("Hidden", "hidden", "sensitive", "private comment"):
        assert s not in json.dumps([info, body])
    with pytest.raises(ValueError):
        c.closest("unbound", sc.modules)


def options():
    return [
        dict(
            target=f"m.O{i}.f",
            choice=f"key{i}",
            endpoint=f"p{i}",
            basis="none",
            context=[i, 1],
            cheap=[3 - i, 1],
        )
        for i in range(3)
    ]


def row(k="a", uid=6):
    return dict(group=k, uid=uid, site=k, member="f", choices=options())


def question(item):
    shown = [dict(target=s["target"], kind="method") for s in item["choices"]]
    return [c.prompt(dict(receiver="x"), shown, flag) for flag in (False, True)]


def test_invert_and_coalesce_complete_presentations():
    a = row()
    b = row("b")
    b["choices"].reverse()
    e = row("e")
    e["choices"] = e["choices"][:1]
    jobs, aliases = d.coalesce([(a, question(a)), (b, question(b)), (e, None)])
    assert len(jobs) == 1 and len(aliases) == 2
    assert aliases["a"]["forward"] == aliases["b"]["reverse"]
    name, payload, meta = next(d.queues(jobs))
    assert name == "duo00" and len(meta) == len(payload) == 2
    assert {t["request"] for t in meta} == set(map(d.m.bank.signature, payload))
    bad = question(a)
    bad[1][1]["content"] = bad[1][1]["content"].replace('"x"', '"y"')
    with pytest.raises(AssertionError):
        d.coalesce([(a, bad)])
    with pytest.raises(AssertionError):
        d.coalesce([(a, question(a)), (a, question(a))])


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "[1]",
        '{"first":"C2","basis":"flow","second":"C2"}',
        '{"first":"C1","basis":"weak","second":"C2"}',
        '{"first":"C1","basis":"other","second":"C2"}',
        '{"first":"C2","basis":"flow","second":null}',
        '{"first":"C02","basis":"flow","second":"-"}',
        '{"first":"C1","basis":"flow","second":"-","ok":true}',
        '{"first":"C1","first":"C1","basis":"flow","second":"-"}',
        '{"first":"C1","basis":"xxx","second":"-"}',
        '{"first":"C3","basis":"flow","second":"-"}',
        '{"first":"C1","basis":"flow","second":"-"}x',
        "{" * 513,
    ],
)
def test_bad_body(text):
    assert c.parse(text, 2) is None


def test_paid_truncation():
    text = '{"first":"C1","basis":"flow","second":"C2"}'
    entry = dict(size=3)
    ok = dict(status="ok", finish_reason="stop", content=text)
    assert paid.decode(entry, ok) == [0, 1, "flow"]
    assert paid.decode(entry, None) is None
    assert paid.decode(entry, ok | dict(status="error")) is None
    assert paid.decode(entry, ok | dict(finish_reason="length")) is None
    assert ctrl.cast(c.parse(text, 3), 3, True) == (2, 1, "flow")
    assert ctrl.cast(c.parse(text, 3), 3, False) == (0, 1, "flow")
    assert ctrl.cast(None, 3, True) is None
    for bad in [(True, None, "direct"), (1, 1, "use"), (3, 2, "flow"), (0, 1, "weak")]:
        with pytest.raises(ValueError):
            ctrl.cast(bad, 3, False)


def test_denial_and_position_conflict():
    invalid = ctrl.top("a", options(), [None, None])
    assert set(invalid) == set(ctrl.LOCAL)
    assert invalid["forward"] is invalid["reverse"] is None
    assert invalid["context"] == invalid["pooled"] == 2 and invalid["cheap"] == 0
    mixed = ctrl.top("a", options(), [(1, None, "weak"), (0, None, "flow")])
    assert mixed["pooled"] == 0
    for field in set(ctrl.LOCAL) - {"forward", "reverse", "pooled"}:
        assert mixed[field] == invalid[field]


def test_hidden_advice_and_site_quota():
    sel = {k: row(k) for k in ("a", "b", "c")}
    sel["b"]["site"] = "a"
    for i, o in enumerate(sel["b"]["choices"]):
        o.update(choice=f"split{i}", endpoint=f"split{i}")
    missing = {k: [None, None] for k in sel}
    guided = {k: [(0, 1, "flow"), (0, None, "direct")] for k in sel}
    a, b = [ctrl.routes(sel, z) for z in (missing, guided)]
    assert set(b["local"]) == set(sel)
    key = str(6)
    out = b["panels"][key]
    other = a["panels"][key]
    assert set(out) == set(ctrl.GLOBAL)
    assert all(
        out[k] == other[k] for k in ("context", "cheap", "hash", "ablation", "diverse", "open")
    )
    assert out["fusion"] != out["ablation"] and other["fusion"] == other["ablation"]
    assert len({len(v) for v in out.values()}) == 1
    for seats in out.values():
        endpoints = {sel[g]["choices"][i]["endpoint"] for g, i in seats}
        assert len(seats) == len(endpoints)
        assert sum(sel[g]["site"] == "a" for g, _ in seats) <= 2
    with pytest.raises(AssertionError):
        ctrl.routes(sel, {})
