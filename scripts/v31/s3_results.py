"""Verify and tabulate portable project-level receipts. No checkout of the projects is needed."""
from __future__ import annotations

from collections import Counter
import json

from scripts.v31.fp_matrix import COLLAPSED
from scripts.v31.fp_joint_config import METERS, CLOCKS
from scripts.v31.s3_graph import included
from scripts.v31.s3_profiles import audit, compare
from scripts.v31.s3_solve import SCHEDULERS
from scripts.v31.s3_sources import PANEL


def percent(x, y):
    return round(100*x/y, 6) if y else ""


def identifies(r):
    return dict(panel="Scale3" if r["uid"] in PANEL else "Dev6", uid=r["uid"], mode=r["mode"],
                arm=r["label"], k=r["k"])


def compact(data):
    return json.dumps(data, separators=(",", ":"), sort_keys=True)


def allocation(r):
    m, data = r["measures"], r["execution"]
    schedule = data["schedule"]
    if r["label"] == "B":
        assert not schedule and not m["visited"]
        return
    assert 0 < m["solver"] <= m["cpu"] <= m["total"]
    assert m["eligible"] + m["oversize"] == schedule["total"]
    assert len(schedule["plan"]) == m["scheduled"] == min(m["eligible"], r["k"])
    assert m["scheduled"] + m["outside"] == m["eligible"]
    assert m["deadline"] + m["visited"] == m["scheduled"]
    assert set(schedule["visits"]) <= set(schedule["plan"])
    assert len(schedule["interpreted"]) == m["interpreted"]


def proof(r):
    m, data = r["measures"], r["execution"]
    assert data["scan"] == (r["label"] == "Scan")
    for key in METERS + CLOCKS:
        assert m[key] == sum(z[key] for z in data["phases"])
    assert m["property_candidates_attempted"] == m["property_candidates_refused"] + m["property_candidates_admitted"]
    assert m["property_cpu_ns"] <= m["contracts_cpu_ns"] <= m["propagate_cpu_ns"]
    d = data["domain"]
    assert d["merged"] == (r["label"] in COLLAPSED)
    assert d["inserted"] == m["admissions"] <= m["attempts"]
    p = data["proof"]
    assert sum(p["owners"].values()) == m["proof_writes"]
    assert m["linked_exports"] == len(p["linked"])
    assert 0 <= p["revoked"] <= p["ever"]
    if r["label"] == "NoV":
        assert not (data["stage_one"] or m["contracts"] or m["proof_writes"] or p["linked"])
    assert data["metrics"]["guards"] <= data["metrics"]["branch_checks"]


def verify_view(view):
    v, hits, sites = (view[k] for k in ("values", "hits", "sites"))
    for label, indices in hits.items():
        assert indices == sorted(set(indices))
        assert len(indices) == v[label + "_hits"] <= min(v[label], v["labels"])
    assert set(hits["linked"]) <= set(hits["joint"]) <= set(hits["raw"]) & set(hits["exact"])
    assert set(hits["exact"]) <= set(hits["exported"])
    assert v["matched1"] == len(hits["exported"])
    assert v["matched1"] + v["wrong1"] + v["exports_elsewhere"] == v["exported"]
    assert v["matches5"] == v["supported5"] + v["shortcut5"]
    assert v["matches5"] + v["wrong5"] == v["predictions5"]
    assert v["closed_violations"] == v["residual"] + v["external"]
    assert v["closed"] == len(set(view["closed"])) and v["closed"] <= v["covered"]
    assert v["singleton"] == len(set(sites["mono"])) <= v["closed_sites"] <= v["calls"]
    assert set(sites["mono"]) <= set(sites["closed"]) & set(sites["known"])


def verify_group(g):
    arms = g["arms"]
    assert len({r["inputs"] for r in arms}) == 1
    assert len({r["label_order"] for r in arms}) == len({r["coordinate_order"] for r in arms}) == 1
    if "critical" in g:
        audit(g["critical"])
    for r in arms:
        assert (r["uid"], r["mode"]) == (g["uid"], g["mode"])
        allocation(r)
        proof(r)
        if "critical" in g and r["label"] in SCHEDULERS:
            assert compare(g["critical"], r) == g["priority"][r["label"]][str(r["k"])]
        for v in r["views"].values():
            verify_view(v)
    verify_panels(g["uid"], arms)


def verify_panels(uid, arms):
    for view in arms[0]["views"]:
        assert len({r["views"][view]["sites"]["layout"] for r in arms}) == 1
        for key in ("labels", "archived", "calls", "expression_labels", "sites", "exits"):
            assert len({r["views"][view]["values"][key] for r in arms}) == 1, (uid, view, key)


def runtime(r):
    data, m = r["execution"], r["measures"]
    frames, d, p = data["frames"], data["domain"], data["proof"]
    costs = {k: m[k] for k in (*METERS, *CLOCKS, "property_unique_candidates", "property_unique_admitted")}
    return dict(**identifies(r), **costs, solver_cpu=m["solver"], cpu_with_clients=m["cpu"],
                total_cpu=m["total"], wall_solver=m["elapsed"], local_ms=m["local_ms"],
                scopes=m["scopes"], statements=m["ir"], eligible=m["eligible"], oversize=m["oversize"],
                scheduled=m["scheduled"], visited=m["visited"], interpreted=m["interpreted"],
                outside=m["outside"], deadline=m["deadline"], truncated=m["truncated"], watchdog=m["watchdog"],
                selections=m["selected"], attempts=m["attempts"], admissions=m["admissions"],
                contracts=m["contracts"], proof_writes=m["proof_writes"], supported_sites=m["linked_sites"],
                published=m["linked_exports"], proof_omitted=p["omitted"], stages=p["stages"],
                properties_ever=p["ever"], properties_withdrawn=p["revoked"], property_last=len(p["last"]),
                packages=m["packages"], owners=compact(m["owned"]), activity=compact(m["counters"]),
                claims=compact(data["queries"]), **data["metrics"], **frames,
                exact=d["final"]["exact"], heuristic=d["final"]["heuristic"],
                speculative=d["final"]["speculative"], residual_open=d["final"]["unresolved"],
                receipt=r["receipt"], **{f"{k}_sha256": v for k, v in r["signatures"].items()})


def performance(r, view, obj):
    v = obj["values"]
    p = r["execution"]["proof"]
    links = [link for link in p["linked"] if included(r["uid"], view, link[2])
             and included(r["uid"], view, link[3])]
    q = Counter(link[0] for link in links)
    return dict(**identifies(r), view=view, spans=r["dataset"], **v,
                recall=percent(v["exported_hits"], v["labels"]),
                share=percent(v["exported_hits"], v["exported"]),
                archive_recall=percent(v["exported_old"], v["archived"]),
                mono_pct=percent(v["singleton"], v["calls"]),
                mono_known_pct=percent(v["singleton"], v["known"]),
                closed_pct=percent(v["closed"], v["sites"]),
                expression_pct=percent(v["expression_raw"], v["expression_labels"]),
                linked_statements=len({s[1] for s in links}), published_links=len(links),
                property_links=sum(n for k, n in q.items() if k.endswith(("PropertyInvocation", "CachedInvocation", "FieldInvocation"))),
                link_families=compact(q), expression_families=compact(obj["sites"]["expression_links"]))


def changed(left, right, field, prefix):
    a, b = (set(v[field]) for v in (left, right))
    return {prefix + "_new": len(b-a), prefix + "_lost": len(a-b), prefix + "_net": len(b)-len(a)}


def contrast(a, b, row):
    for view, before in a["views"].items():
        after = b["views"][view]
        out = dict(**identifies(b), view=view, control=a["label"], **row["equal"], **row["changes"][view])
        for key in ("exported", "raw", "exact", "joint", "linked"):
            out.update(changed(before["hits"], after["hits"], key, key))
        added = set(after["hits"]["joint"])-set(before["hits"]["joint"])
        out["proof_backed_joint_gain"] = len(added & set(after["hits"]["linked"]))
        out.update(changed(before, after, "closed", "verified"))
        out.update(changed(before["sites"], after["sites"], "mono", "mono"))
        assert out["mono_gain"] == out["mono_new"] and out["mono_loss"] == out["mono_lost"]
        yield out


def paired(g):
    index = {r["label"]: r for r in g["arms"] if r["k"] == 200}
    for row in g["contrasts"]:
        left, right = row["left"], row["right"]
        if right in COLLAPSED and left not in COLLAPSED:
            assert all(row["equal"].values())
            a, b = (index[k]["execution"] for k in (left, right))
            assert a["incoming"] == b["incoming"] and a["domain"]["before"] == b["domain"]["before"]
        yield from contrast(index[left], index[right], row)
