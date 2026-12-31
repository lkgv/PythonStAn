"""Reconcile effects on the method, external view, admissions and type records."""

from __future__ import annotations

from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.native_report import fingerprint
from scripts.v31.property_audit import check_measure, check_rows, pair
from scripts.v31.property_measure import RULES
from scripts.v31.recursive_trial import METHODS, SCOPE
from scripts.v31.replay_grid import admitted, restore
from scripts.v31.replay_isolate import arm_summary
from scripts.v31.replay_library import audit
from scripts.v31.supplement_grid import blends
from scripts.v31.trial_tables import safe_counts

OWNER = "furl.furl.furl"
OTHER = "furl.furl.idna_encode"


def accessors(case):
    item = case["item"]
    rows = item["projections"]
    reads = [(r, w) for r, w in zip(rows, case["witnesses"], strict=True) if r["caller"] == SCOPE]
    getters = {pair(r)[1] for r, w in reads}
    assert len(reads) == 10 and len(getters) == 9
    for r, w in reads:
        assert r["public"] and w["line_hit"] and w["witnessed"]
        assert r["line"] == 1433 and r["provenance"] == "HeuristicSeed"
    return getters


def tuples(names):
    return sorted([[SCOPE, t, 1433, "Exact" if t == OTHER else "HeuristicSeed"] for t in names])


def account(evidence, mask, entries, getters):
    proposed = [m if x == "1" else SCOPE for x, m in zip(mask, METHODS, strict=True)]
    assert proposed == [r["callee"] for r in entries]
    raw = set(proposed) | {OTHER}
    actual = {*METHODS, OTHER} | getters
    assert evidence["observed"] == sorted(actual) and len(actual) == 13
    assert evidence["direct"] == tuples(raw)
    recursive = SCOPE in raw
    assert evidence["incoming"] == tuples({SCOPE} if recursive else set())
    assert evidence["receiver"] == [[[OWNER] if recursive else [], True]]
    exports = raw | getters if recursive else raw
    assert evidence["exported"] == tuples(exports)
    assert not raw & getters
    assert len(exports & actual) == 1 + mask.count("1") + 9 * int(recursive)
    return dict(
        self_slots=mask.count("0"),
        self_pair=int(recursive),
        self_candidates=len(evidence["receiver"][0][0]),
        raw_hits=len(raw & actual),
        getter_hits=len(exports & getters),
        exported_hits=len(exports & actual),
        projected_hits=len((exports | getters) & actual),
    )


def admissions(job, table, parts, cell, base):
    arm = job["arm"]
    spec = blends(table, arm, parts, job["mask"])
    inventory = restore(cell["report"], base, spec, arm)
    lookup = {r["key"]: r for r in spec["offers"]}
    field = "model" if arm == "O2" else "static"
    assert len({e["slot"] for e in cell["entries"]}) == 3
    for entry, (ident,) in zip(cell["entries"], parts, strict=True):
        admitted(entry, lookup[ident], inventory["items"][ident], field)


def safety(row, cells, seen):
    first, second, delta = row["source"], row["destination"], row["effect"]
    counts = safe_counts("Furl", first + "." + second, delta, "global")
    validate(delta["changes"])
    validate(row["projected"])
    assert delta["proof"] == cells[second]["report"]["published"]
    for i, name in enumerate((first, second)):
        summary = arm_summary(delta, i)
        assert seen.setdefault(name, summary) == summary
        assert delta["emissions"][i] == cells[name]["report"]["emissions"]
        projections = cells[name]["projection"]["policies"]["named"]["changes"]
        side = ("before", "after")[i]
        for v in VIEWS:
            assert projections[v]["after"] == row["projected"][v][side]
    for k, changed in (("source", 1), ("fallback", 0)):
        info = delta[k]
        assert info["before"] == info["after"] == info["unchanged"] + changed
    return counts


def projection(job, cell, summary, previous, grid):
    report = cell["report"]
    arm, mask, prior = job["arm"], job["mask"], job["prior"]
    actual = cell["projection"]
    receipt = actual["item"]
    assert receipt["arm"] == arm and receipt["treatment"] == job["identity"]
    assert (
        receipt["signature"] == report["published"] and receipt["emissions"] == report["emissions"]
    )
    assert actual["initial"] == cell["sites"]
    assert receipt["name"] == arm + "." + (prior or mask)
    if prior:
        earlier = arm + "." + prior
        assert actual == previous[earlier]
        assert all(cell[f] == grid[earlier][f] for f in ("report", "sites", "library"))
    evidence = check_rows(41, actual)
    for policy in RULES:
        measures = list(check_measure(actual, evidence, summary["views"], cell["sites"], policy))
        assert len(measures) == len(VIEWS)
    assert cell["library"]["seal"] == report["seal"]
    audit(cell["library"], report, summary["safety"])
    return fingerprint(receipt["projections"])
