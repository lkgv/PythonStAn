"""Post-solve graph, site and endpoint measures. Only dynamic evidence supplies hits."""
from __future__ import annotations

from collections import Counter

from scripts.v31.fp_native_support import bridge
from scripts.v31.indirect import adjacency, levels, projections
from scripts.v31.native import canonical
from scripts.v31.s3_panel import driver


def included(uid, view, name):
    return view == "All" or not driver(uid, canonical(name))


def filtered(uid, view, items):
    return {e for e in items if included(uid, view, e[0]) and included(uid, view, e[-1])}


def reach(graph, observed, certified):
    # Count direct unsupported exports for reference callers separately from
    # indirect unsupported endpoints after excluding observed direct neighbors.
    reference = adjacency(observed)
    layers = projections(graph, observed, certified)
    totals = Counter()
    for source, neighbors in reference.items():
        direct = layers[0].get(source, set())
        truth = levels(reference, source, neighbors)[5]
        out, seen, exact = [levels(m, source, neighbors)[5] for m in layers]
        assert exact <= seen <= out & truth
        totals.update(origins=1, direct=len(direct), wrong1=len(direct-neighbors),
                      matched1=len(direct & neighbors), predictions5=len(out), truth5=len(truth),
                      supported5=len(seen), exact5=len(exact), matches5=len(out & truth),
                      shortcut5=len((out & truth)-seen), wrong5=len(out-truth))
    totals["exports_elsewhere"] = len(graph)-totals["direct"]
    assert totals["matched1"] == len(graph & observed)
    return totals


def site_counts(uid, view, sites, expressions):
    considered = [r for r in sites if included(uid, view, r["module"])]
    proved, raw, owned = set(), set(), set()
    counts = Counter()
    for r in considered:
        names = set(r["exact"])
        estimates = names.union(r["heuristic"])
        counts.update(calls=1, known=bool(estimates), exact_sites=bool(names), closed_sites=r["closed"],
                      singleton=r["mono"], single_total=len(estimates) == 1, targets=len(estimates),
                      exact_targets=len(names), open_single=len(estimates) == 1 and not r["closed"],
                      transparent=r["mono"] and not r["opaque"], links=len(r["owned"]))
        stamp = (r["scope"], *r["span"])
        raw.update((*stamp, q) for q in names)
        owned.update((*stamp, q) for _, q in r["owned"])
        if r["mono"]:
            proved.add((*stamp, next(iter(names))))
    counts.update(expression_labels=len(expressions), expression_raw=len(raw & expressions),
                  expression_closed=len(proved & expressions), expression_linked=len(owned & expressions))
    return counts


def panels(row, uid, view):
    return {k: filtered(uid, view, v) for k, v in bridge(row, "All").items()}


def stats(row, uid, view, obs):
    observed = filtered(uid, view, obs["trace"]["both"])
    historic = filtered(uid, view, obs["archive"])
    expressions = filtered(uid, view, obs["expression"])
    graph = panels(row, uid, view)
    tally = dict(labels=len(observed), archived=len(historic), common_labels=len(historic & observed))
    for k, pairs in graph.items():
        tally[k] = len(pairs)
        tally[k + "_hits"] = len(pairs & observed)
        tally[k + "_old"] = len(pairs & historic)
    tally.update(reach(graph["exported"], observed, graph["exact"]))
    tally.update(site_counts(uid, view, row["projection"]["sites"], expressions))
    assert tally["joint_hits"] <= min(tally["raw_hits"], tally["exact_hits"])
    return tally


def direct_diff(left, right, uid, view, obs):
    old, new = panels(left, uid, view), panels(right, uid, view)
    labels = filtered(uid, view, obs["trace"]["both"])
    results = {}
    for k in ("exported", "exact", "raw", "joint", "linked"):
        gained, lost = new[k]-old[k], old[k]-new[k]
        results[k] = dict(added=len(gained), removed=len(lost), gain=sorted(gained & labels),
                          loss=sorted(lost & labels), supported=sorted(gained & new["linked"] & labels))
    return results


def _sites(row, uid, view):
    return {r["stmt"]: r for r in row["projection"]["sites"] if included(uid, view, r["module"])}


def _track(counts, r, s, a, b):
    gained = s["mono"] and not r["mono"]
    lost = r["mono"] and not s["mono"]
    counts.update(mono_gain=gained, mono_loss=lost, smaller=bool(b) and b < a,
                  wider=bool(a) and a < b, emptied=bool(a) and not b,
                  certified_narrow=s["closed"] and bool(b) and b < a,
                  close_gain=s["closed"] and not r["closed"])
    return gained, lost


def changes(left, right, uid, view):
    old, new = _sites(left, uid, view), _sites(right, uid, view)
    assert set(old) == set(new)
    counts, examples = Counter(), []
    for stmt, r in old.items():
        s = new[stmt]
        assert (r["span"], r["scope"]) == (s["span"], s["scope"])
        a, b = (set(k["exact"]).union(k["heuristic"]) for k in (r, s))
        gained, lost = _track(counts, r, s, a, b)
        if gained or lost or r["owned"] != s["owned"]:
            examples.append((stmt, r["scope"], r["span"], gained, lost, sorted(a), sorted(b),
                             r["owned"], s["owned"]))
    return dict(counts=counts, sites=examples)
