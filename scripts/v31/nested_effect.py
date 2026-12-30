"""Link the two nested WTForms IR calls to the exact masked expressions."""

from __future__ import annotations

import ast
import json

from scripts.v31.anchor_measure import publication, record_pair, verify_seal
from scripts.v31.anchor_trial import GLOBAL
from scripts.v31.input_audit import require_tree
from scripts.v31.matched import LIMIT
from scripts.v31.native import canonical, truth_for
from scripts.v31.native_report import fingerprint
from scripts.v31.nested_trial import CLOCK, LINE, MASKS, SCOPE, STMTS, TASK, hit
from scripts.v31.replay_receiver import receipts

from pythonstan.frontend.semantic_index_v31 import Lens, members
from pythonstan.untrusted_llm.native_links_v31 import full_span


def source_info(root):
    require_tree(TASK, root)
    lens = Lens(root, legacy_locations=True)
    assert {CLOCK, SCOPE}.isdisjoint(lens.ambiguous)
    sites = [
        q for q in members(lens.defs[SCOPE].node) if isinstance(q, ast.Call) and q.lineno == LINE
    ]
    outer, inner = sites
    assert isinstance(outer.func, ast.Attribute) and outer.func.value is inner
    assert isinstance(inner.func, ast.Attribute)
    fn = lens.defs[CLOCK].node
    return dict(
        locations=[full_span(SCOPE, q) for q in (inner, outer)],
        names=[inner.func.attr, outer.func.attr],
        arity=[len(inner.args), len(outer.args)],
        owner=lens.defs[CLOCK].owner,
        decorators=len(fn.decorator_list),
        parameters=len(fn.args.posonlyargs + fn.args.args),
        source=lens.digest,
    )


def tagged(raw, field):
    return sorted(
        {
            label
            for a, b, line, label in raw[field]
            if (canonical(a), canonical(b), line) == (SCOPE, CLOCK, LINE)
        }
    )


def examine(folder, original, arm, mask):
    file = f"{arm}/{mask}.json"
    before = json.loads((folder / "unscored" / file).read_text())
    raw = json.loads((folder / file).read_text())
    verify_seal(raw, before)
    assert raw["arm"] == arm and raw["uid"] == TASK and raw["mode"] == "global"
    assert raw["settled"] and not raw["exhausted"] and raw["local_budget"] is None
    assert raw["offers"] == original["offers"] and raw["accepted"] == original["accepted"]
    intervention = dict(raw["intervention"])
    detail = intervention.pop("nested")
    assert detail["mask"] == mask and intervention == original["intervention"]
    verified_slots(raw, detail)
    if mask == "11":
        assert receipts(raw) == receipts(original)
        assert raw["r10"] == original["r10"] and raw["inclusion"] == original["inclusion"]
    return raw, dict(
        detail=detail,
        seal=raw["unscored_hash"],
        export=tagged(raw, "edges"),
        raw=tagged(raw, "raw"),
        receiver=fingerprint(raw["receiver"]),
    )


def gather(folder):
    src = source_info(folder / "masked" / str(TASK))
    obs, _ = truth_for(TASK)
    cases = {}
    for a in GLOBAL:
        _, base = publication(folder / "anchor-guard", "global", a, TASK)
        by_mask = {}
        for mask in MASKS:
            row, event = examine(folder / "nested", base, a, mask)
            by_mask[mask] = dict(**event, changes=record_pair((base, row), obs))
            print("nested", a, mask, event["export"], flush=True)
        cases[a] = by_mask
    return dict(code=src, observed=(SCOPE, CLOCK) in obs, arms=cases)


def verified_slots(raw, detail):
    rows = [r for r in raw["accepted"] if hit(r)]
    assert len(rows) == len(STMTS) and all(len(r) == 6 and r[5] for r in rows)
    slots = {r[2]: r[3] for r in rows}
    assert sum(r[5] for r in raw["accepted"]) == LIMIT
    assert slots == {r["stmt"]: r["slot"] for r in detail["items"]}
