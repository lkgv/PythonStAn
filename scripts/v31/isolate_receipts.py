"""Public checks of the masked tree, request identity, and shared solver opportunities."""

from __future__ import annotations

import json

from scripts.v31.isolate_decisions import BASE, identity, key, options
from scripts.v31.isolated_source import MANIFEST, include
from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.replay_anchor import initial, screen
from scripts.v31.replay_receiver import DECISIONS


def digest(value):
    assert type(value) is str and len(value) == 64 and len(bytes.fromhex(value)) == 32


def check_lock(uid, inputs, table):
    assert table["uid"] == inputs["uid"] == uid
    items = table["offers"]
    fields = {"model", "available", "reason"}
    fresh = [{k: v for k, v in r.items() if k not in fields} for r in items]
    assert table["lock"] == fingerprint(dict(**inputs, offers=fresh))
    assert len(items) == min(80, inputs["pool"]) == len({r["key"] for r in items})
    assert len(items) == len({r["request"] for r in items})
    assert set(inputs["graph"]) == {"edges", "types", "raw"}
    for v in inputs["graph"].values():
        digest(v)
    full = json.loads(MANIFEST.read_text())[str(uid)]["files"]
    retained = {p: h for p, h in full.items() if include(p)}
    assert retained
    assert table["source"] == json.loads(DECISIONS.read_text())[str(uid)]["source"]
    inventory = inputs["inventory"]
    assert inventory == dict(
        removed=len(full) - len(retained),
        kept=len(retained),
        files=fingerprint(retained),
        source=table["source"],
    )
    return inventory


def receipt(row, old):
    """Canonical menu order hides changes in the static ranking order."""
    digest(row["request"])
    assert row["static"] == row["candidates"][0]
    assert row["static"] in row["allowed"]
    prior = (old or {}).get("decisions", {}).get("model", {})
    assert row["available"] is (row["request"] == prior.get("request"))
    if old:
        assert all(row[x] == old[x] for x in ("scope", "line", "column", "key"))
    if row["available"]:
        assert set(row["candidates"]) == set(old["candidates"])
        assert row["model"] == prior["target"] == old["model"]
        assert row["model"] is None or row["model"] in row["allowed"]
        assert row["reason"] == prior["reason"]
    else:
        assert row["model"] is None and row["reason"] == "not covered"


def scheduling(items, lookup):
    assert len({r["key"] for r in items}) == len(items)
    for r in items:
        receipt(r, lookup.get(r["key"]))
    common = [(r, lookup[r["key"]]) for r in items if r["key"] in lookup]
    paired = [(r, b) for r, b in common if r["available"]]
    return dict(
        old=len(lookup),
        new=len(items),
        overlap=len(common),
        new_only=len(items) - len(common),
        old_only=len(lookup) - len(common),
        changed_request=len(common) - len(paired),
        available=len(paired),
        **drift(paired),
    )


def drift(paired):
    return dict(
        reranked=sum(r["candidates"] != b["candidates"] for r, b in paired),
        rank1_changed=sum(r["static"] != b["static"] for r, b in paired),
        allowed_changed=sum(set(r["allowed"]) != set(b["allowed"]) for r, b in paired),
        shield_changed=sum(r["protected"] != b["protected"] for r, b in paired),
        chosen=sum(bool(r["model"]) for r, _ in paired),
        paired_equal=sum(r["static"] == r["model"] for r, _ in paired),
    )


def opportunity(uid, inputs, plan):
    table = plan["choices"]
    assert plan["design"] == {a: key(table, a) for a in BASE}
    inv = check_lock(uid, inputs, table)
    all_rows = json.loads((PUB / "selector_receipts.json").read_text())
    lookup = {r["key"]: r for r in all_rows if r["uid"] == uid and r["scheduled"]}
    assert len(lookup) == len(options(table, "fixed_O2")["offers"])
    assert options(table, "S2") == options(table, "O2")
    results = scheduling(table["offers"], lookup)
    return dict(
        project=NAMES[uid],
        removed=inv["removed"],
        kept=inv["kept"],
        pool=inputs["pool"],
        solves=len(set(plan["design"].values())),
        **results,
    )


def guard(arm, details, offered):
    digest(details["published"])
    assert details["offers"] == fingerprint(offered)
    if arm == "H":
        assert not details["guard"] and not offered["offers"]
        return
    pre = details["guard"]
    digest(pre["initial"])
    assert pre["anchors"] >= 0
    by_key = {r["key"]: r for r in offered["offers"] if r["protected"]}
    field = "model" if identity(arm) == "O2" else "static"
    assert pre["items"].keys() == by_key.keys()
    for k, x in pre["items"].items():
        screen(x)
        assert x["offered"] == bool(by_key[k][field])


def audit_reports(plan, reports, original):
    assert reports.keys() == set(BASE) | {"original_S2", "original_O2"}
    table = plan["choices"]
    for arm, row in reports.items():
        label = arm.replace("original_", "fixed_")
        guard(label, row, options(table, label))
        if arm.startswith("original_"):
            assert row["seal"] is None
            if original is not None:
                x = original["arms"][arm.removeprefix("original_")]
                assert row["emissions"] == x["emissions"][1]
                assert row["published"] == x["proof"]
        else:
            digest(row["seal"])
    for a, b in (("S2", "O2"), ("fixed_S2", "fixed_O2")):
        assert initial(reports[a]["guard"]) == initial(reports[b]["guard"])
    by_digest = {}
    for arm, value in plan["design"].items():
        assert by_digest.setdefault(value, reports[arm]) == reports[arm]
