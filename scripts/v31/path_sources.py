"""Rebuild dictionary-path premises, exclusively from masked source and proved proposals."""

from __future__ import annotations

import ast
import json
from collections import defaultdict
from dataclasses import asdict

from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, mask
from scripts.v31.native_report import PUB
from scripts.v31.replay_contracts import clause

from pythonstan.clients_and_eval.dict_paths_v31 import Dispatch, Queries, Shape, Site, verify
from pythonstan.clients_and_eval.normal_contracts_v31 import Body, identity
from pythonstan.frontend.semantic_index_v31 import Lens

ARMS = ("outer", "structural", "deepseek", "repair")
RECEIPT = PUB / "path_graph.json"


def claims():
    data = {}
    for name in ("contracts", "contract_repair"):
        for row in json.loads((PUB / (name + ".json")).read_text())["proofs"]:
            uid, arm = row["uid"], row["arm"]
            assert (uid, arm) not in data
            data[uid, arm] = (row["snapshot"], [clause(x["claim"]) for x in row["proved"]])
    for uid in DEV:
        snap, group = data[uid, "structural"]
        data[uid, "outer"] = (snap, [c for c in group if c.fact[0] == "outer"])
    assert len(data) == len(DEV) * len(ARMS)
    return data


def by_name(index):
    table = defaultdict(list)
    for fn in index.defs.values():
        if fn.owner:
            class_name = fn.owner.rsplit(".", 1)[-1].casefold()
            table[fn.module, class_name, fn.short].append(fn)
    return table


def propose(index, table, site):
    """A lexical match only proposes a possible premise. No proof of dispatch."""
    fn = index.defs[site.caller.scope]
    expr = fn.node.body[-1].value
    value = next(v for k, v in zip(expr.keys, expr.values, strict=True) if k.value == site.key)
    assert isinstance(value, ast.Call)
    assert site.span == (value.lineno, value.col_offset, value.end_lineno, value.end_col_offset)
    target = value.func
    if not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Attribute):
        return None
    options = table.get((fn.module, target.value.attr.casefold(), target.attr), ())
    if len(options) != 1:
        return None
    candidate = options[0]
    if candidate.name in index.ambiguous or candidate.owner in index.ambiguous:
        return None
    return identity(index, candidate.name)


def build_one(index, table, proposed):
    query = verify(index, proposed)
    available = {s.body for s in query.shapes}
    guards = []
    for shape in query.shapes:
        for site in shape.sites:
            target = propose(index, table, site)
            if target in available:
                guards.append(Dispatch(site, (target,), open=False))
    return dict(shapes=[asdict(s) for s in query.shapes], guards=[asdict(g) for g in guards])


def generate(root=None):
    data = claims()
    graph = {}
    for uid in DEV:
        path = mask(uid) if root is None else root / str(uid)
        require_tree(uid, path)
        index = Lens(path)
        table = by_name(index)
        for arm in ARMS:
            snap, proposed = data[uid, arm]
            assert snap == index.digest
            graph[f"{uid}.{arm}"] = build_one(index, table, proposed)
    return json.loads(json.dumps(graph))


def site_at(site):
    return Site(Body(**site["caller"]), site["key"], tuple(site["span"]))


def decode(entry, snapshot, proposed):
    expected = {c.scope: c.fact[1:] for c in proposed if c.is_return and c.fact[0] == "keys"}
    shapes = read_shapes(entry, snapshot, expected)
    return Queries(tuple(shapes)), read_guards(entry, shapes)


def read_shapes(entry, snapshot, expected):
    shapes = []
    for item in entry["shapes"]:
        body = Body(**item["body"])
        keys = tuple(item["keys"])
        assert body.snapshot == snapshot and keys == expected.pop(body.scope)
        sites = tuple(site_at(r) for r in item["sites"])
        assert len({r.key for r in sites}) == len(sites)
        assert all(r.caller == body and r.key in keys and r.span[:2] < r.span[2:] for r in sites)
        shapes.append(Shape(body, keys, sites))
    assert not expected
    return shapes


def read_guards(entry, shapes):
    possible = {s for v in shapes for s in v.sites}
    live = {v.body for v in shapes}
    guards = {}
    for g in entry["guards"]:
        site = site_at(g["site"])
        direct = tuple(Body(**b) for b in g["direct"])
        assert site in possible and len(direct) == 1 and direct[0] in live
        assert g["open"] is False and site not in guards
        guards[site] = Dispatch(site, direct, False)
    return guards
