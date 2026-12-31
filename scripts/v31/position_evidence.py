"""Link direct calls to the original spans of frozen, annotation-stripped expressions."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, ROOT, canonical
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import gather
from scripts.v31.runtime_witness import BACKENDS, MODES, PHASES, check_outcomes, merge, rows
from scripts.v31.site_alignment import span_map

LEVELS = ("pair", "line", "exact")
VARIANTS = ("static", "model", "forward", "reverse", "no_tools")


def tickets():
    source = json.loads((PUB / "selector_receipts.json").read_text())
    extra = {(r["uid"], r["key"]): r["decision"] for r in gather()}
    selected = defaultdict(list)
    for r in source:
        if not r["scheduled"]:
            continue
        key = r["uid"], r["key"]
        arms = {a: r[a] for a in VARIANTS[:2]}
        if len(r["candidates"]) > 1:
            full = extra.pop(key)
            assert full.items() >= arms.items() and set(full) == set(VARIANTS)
            arms = full
        assert r["candidates"][0] == r["static"] and r["model"] == r["decisions"]["model"]["target"]
        assert len(r["candidates"]) == len(set(r["candidates"]))
        selected[key[0]].append(dict(r, arms=arms))
    assert not extra and set(selected) == set(DEV)
    assert sum(map(len, selected.values())) == 366
    return selected


def read(path: Path, uid, kind):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000_000:
        raise ValueError("Invalid observations")
    data = json.loads(path.read_text())
    assert data["uid"] == uid and data["kind"] == kind and data["status"] in (0, 1)
    check_outcomes(data)
    assert data["edges"]["passed"]
    return data


def mapped(uid, items, staged=None):
    if staged:
        from scripts.v31.position_sources import map_fresh

        lookup, stats = map_fresh(uid, staged)
    else:
        require_tree(uid, ROOT / f"runs/v31/masked/{uid}")
        lookup, stats = span_map(uid)
    coords = {}
    for item in items:
        where = f"{item['scope']}@{item['line']}.{item['column']}"
        key = item["key"]
        assert key not in coords
        coords[key] = lookup.get(where)
    return coords, stats


def index(data, phase):
    table = defaultdict(set)
    for src, line, a, b, col, last, tgt in rows(data, "edges", phase):
        assert all(type(x) is int for x in (line, a, b, col, last))
        table[canonical(src)].add((canonical(tgt), line, (a, b, col, last)))
    return table


def support(events, loc):
    pair = {name for name, _, _ in events}
    if loc is None:
        return pair, set(), set(), set()
    line = {name for name, num, span in events if num == loc[0] or span[0] == loc[0]}
    exact = {name for name, _, span in events if tuple(span) == tuple(loc)}
    other = {name for name, _, span in events if span[0] == loc[0] and tuple(span) != tuple(loc)}
    return pair, line, exact, other


def reduce_to_menu(sets, menu):
    return {
        k: dict(count=len(v), menu=sorted(menu & v))
        for k, v in zip((*LEVELS, "other"), sets, strict=True)
    }


def at_site(item, phases, location):
    loc, single = location or (None, None)
    menu = set(item["candidates"])
    result = dict(bounds=loc, single=single)
    for phase, backends in phases.items():
        observed = [support(by_src.get(item["scope"], ()), loc) for by_src in backends]
        values = [merge(a, b) for a, b in zip(*observed, strict=True)]
        result[phase] = {m: reduce_to_menu([v[m] for v in values], menu) for m in MODES}
    return result


def describe(data):
    flat = {key: v for key, v in data.items() if key != "edges"}
    return dict(
        **flat, digest=fingerprint(data), events={k: len(v) for k, v in data["edges"].items()}
    )


def project(uid, folder, items, staged=None):
    data = [read(folder / f"{uid}-{k}" / "observations.json", uid, k) for k in BACKENDS]
    coords, stats = mapped(uid, items, staged)
    phases = {phase: [index(d, phase) for d in data] for phase in PHASES}
    table = {r["key"]: at_site(r, phases, coords[r["key"]]) for r in items}
    return dict(uid=uid, mapping=stats, captures=list(map(describe, data)), sites=table)


def check_sets(groups, menu):
    for level in (*LEVELS, "other"):
        data = [groups[k][level] for k in MODES]
        a, b, common, union = map(lambda r: set(r["menu"]), data)
        assert a | b == union and a & b == common and union <= menu
        x, y, z, w = [r["count"] for r in data]
        assert 0 <= z <= min(x, y) <= max(x, y) <= w and x + y == z + w
        for r in data:
            assert len(r["menu"]) <= r["count"] and sorted(set(r["menu"])) == r["menu"]


def check_levels(group, location):
    for small, large in [("exact", "line"), ("other", "line"), ("line", "pair")]:
        assert group[small]["count"] <= group[large]["count"]
        assert set(group[small]["menu"]) <= set(group[large]["menu"])
    if location is None:
        assert group["line"]["count"] == 0


def check_site(row, receipt):
    for phase in PHASES:
        check_sets(receipt[phase], set(row["candidates"]))
        for mode in MODES:
            check_levels(receipt[phase][mode], receipt["bounds"])
    for mode in MODES:
        for level in (*LEVELS, "other"):
            a, b = [receipt[p][mode][level] for p in PHASES]
            assert set(a["menu"]) <= set(b["menu"]) and a["count"] <= b["count"]


def validate(uid, items, proof):
    assert proof["uid"] == uid
    assert len(items) == len(proof["sites"])
    for row in items:
        check_site(row, proof["sites"][row["key"]])
    assert tuple(z["kind"] for z in proof["captures"]) == BACKENDS
    for capture in proof["captures"]:
        check_outcomes(capture)
        assert capture["uid"] == uid and capture["events"]["passed"] > 0
