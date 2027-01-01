"""Separate positive paths, conditional paths and client effects on the signed X matrix."""

from __future__ import annotations

from collections import Counter, defaultdict

from scripts.s3 import agile_coupled as c, agile_native as a
from scripts.v31.fp_domain import digest
from scripts.v31.native import canonical
from scripts.v31.s3_panel import driver


def roles(uid, events, points, expressions):
    operations = defaultdict(Counter)
    labels = defaultdict(Counter)
    physical = []
    taken = set()
    for sid, left, right, line, status, block in events:
        host, target = canonical(left), canonical(right)
        source = points[sid]
        assert source[:2] == (host, line)
        assert block["site"] == sid
        identity = (sid, block["target"])
        assert identity not in taken
        taken.add(identity)
        proof = block["proof"]
        path = proof["path"]
        assert path
        op = block["operation"]
        positive = status == "Exact"
        assert status in ("Exact", "HeuristicSeed")
        guaranteed = proof["anchor"] is not None and block["receiver"]["ident"] is not None
        assert positive == guaranteed
        flags = ["events"]
        if positive:
            assert proof["request"] is None
            origin = proof["allocation"]
            assert origin is not None and origin in points
            flags.append("rooted")
            if not driver(uid, points[origin][0]):
                flags.append("production_origin")
                if all(not driver(uid, points[s["site"]][0]) for s in path):
                    flags.append("production_steps")
            physical.append([sid, host, target, line, op, proof["anchor"], origin])
        else:
            flags.append("conditional")
            flags.append("named" if proof["request"] is not None else "structural")
        if op.startswith("inner_"):
            assert not positive and proof["request"] is not None
        if op == "operator_delegation":
            assert positive and proof["request"] is None
        if not driver(uid, host) and not driver(uid, target):
            flags.append("production_endpoints")
        if (*source, target) in expressions:
            flags.append("span")
            if positive:
                flags.append("rooted_span")
        operations[op].update(flags)
        labels[a.pair(uid, (host, target))].update(flags)
    return dict(operations), labels, digest(sorted(physical))


def evidence(row, events, points, expr, tag, u):
    by, labels, stamp = roles(u, events, points, expr)
    changed = set()
    for r in row["projection"]["sites"]:
        if r.get("closed"):
            changed.add(r["stmt"])
    return dict(
        positive=stamp,
        by_action=by,
        closed=digest(sorted(changed)),
        dispatch={k: dict(v) for k, v in labels.items() if v.get("production_endpoints")},
        contract_ns=row["contracts_cpu_ns"],
        solver_ns=row["solver_cpu_ns"],
        property_ns=row["property_cpu_ns"],
        counts=row["projection"]["supplemental"]["all_counters"],
        tag=tag,
    )


def check(unit, tag):
    assert tag in c.LABELS
    details = unit["details"]
    assert details["tag"] == tag
    hits = Counter()
    for _op, x in details["by_action"].items():
        assert all(type(v) is int and v >= 0 for v in x.values())
        assert x.get("production_steps", 0) <= x.get("production_origin", 0) <= x.get("rooted", 0)
        assert x.get("rooted", 0) + x.get("conditional", 0) == x["events"]
        assert x.get("named", 0) + x.get("structural", 0) == x.get("conditional", 0)
        assert x.get("rooted_span", 0) <= min(x.get("rooted", 0), x.get("span", 0))
        hits.update(x)
    assert hits["events"] == unit["certificate"]["events"]
    assert hits["production_endpoints"] == sum(y["events"] for y in details["dispatch"].values())
    for name, counts in details["dispatch"].items():
        assert len(name) == 24 and counts["production_endpoints"] == counts["events"]
    for k, data in unit["views"]["Production"]["delta"].items():
        corresponding = details["dispatch"].get(k, {})
        assert data["positive"] == bool(corresponding.get("rooted"))
        assert data["directed"] == bool(corresponding.get("named"))
    measures = unit["costs"]["pass_counters"]
    assert measures.get("operator_attempts", 0) <= (0 if tag == "s6xk" else 64)
    assert measures.get("operator_emitted", 0) == details["by_action"].get(
        "operator_delegation", {}
    ).get("events", 0)
    return hits
