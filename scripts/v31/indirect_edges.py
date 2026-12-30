"""Post-hoc sensitivity of five-hop endpoints under one observed edge change."""

from __future__ import annotations

import json
from collections import Counter

from scripts.v31.indirect import VIEWS, adjacency, levels, single_view
from scripts.v31.native import DEV, NAMES, truth_for, write
from scripts.v31.native_report import PUB, fingerprint, load, verified

DIRECTIONS = (("gain", "H", "AO2"), ("loss", "AO2", "H"))


def reach(edges, excluded, sources):
    adj = adjacency(edges)
    return {(u, v) for u in sources for v in levels(adj, u, excluded[u])[5]}


def analyze(old, new, observed):
    assert (old | new) <= observed
    ref = adjacency(observed)
    gain = reach(new, ref, ref) - reach(old, ref, ref)
    origins = {a for a, _ in gain}
    extra = {}
    for e in sorted(new - old):
        suffices = reach(old | {e}, ref, origins) & gain
        needed = gain - reach(new - {e}, ref, origins)
        extra[e] = (suffices, needed)
    return gain, extra


def contributors(changes):
    sufficient, necessary, both = Counter(), Counter(), Counter()
    for x, y in changes.values():
        sufficient.update(x)
        necessary.update(y)
        both.update(x & y)
    return sufficient, necessary, both


def pattern(gain, changes):
    s, n, both = contributors(changes)
    counts = Counter(a for a, _ in gain)
    return dict(
        endpoints=len(gain),
        origins=len(counts),
        largest_origin=max(counts.values(), default=0),
        direct_changes=len(changes),
        no_single_edge=len(gain) - len(s),
        one_sufficient=sum(v == 1 for v in s.values()),
        several_sufficient=sum(v > 1 for v in s.values()),
        any_necessary=len(n),
        both=len(both),
        several_necessary=sum(v > 1 for v in n.values()),
        largest_single=max((len(x) for x, y in changes.values()), default=0),
        largest_necessary=max((len(y) for x, y in changes.values()), default=0),
    )


def detail(named, change, difference, is_exact, source, hints):
    suffices, needed = difference
    return dict(
        scope=list(change) if named else [],
        edge=fingerprint(change),
        exact=change in is_exact,
        proposal="source" if change in source else "other" if change in hints else "none",
        sufficient=len(suffices),
        necessary=len(needed),
        both=len(suffices & needed),
        sufficient_origins=len({a for a, b in suffices}),
        necessary_origins=len({a for a, b in needed}),
    )


def annotations(raw, view):
    hints = {p for p, _ in verified(raw, view)}
    source = {p for p, _ in verified(raw, view, source=True)}
    assert source <= hints
    return source, hints


def redact(record, view):
    return dict(caller=record[0] if view == "Production" else "", pair=fingerprint(record))


def evidence(gain, changes, view):
    results = []
    for q in sorted(gain):
        added = [fingerprint(e) for e, (x, y) in changes.items() if q in x]
        needed = [fingerprint(e) for e, (x, y) in changes.items() if q in y]
        results.append(
            dict(origin=fingerprint(q[0]), sufficient=added, necessary=needed, **redact(q, view))
        )
    return results


def per_view(project, view, raw, truth):
    obs, graphs = single_view(raw, view, truth)
    for direction, a, b in DIRECTIONS:
        gain, changes = analyze(graphs[a][0] & obs, graphs[b][0] & obs, obs)
        source, hints = annotations(raw[b], view)
        entries = [
            detail(view == "Production", e, counts, graphs[b][1], source, hints)
            for e, counts in changes.items()
        ]
        yield dict(
            project=project,
            view=view,
            direction=direction,
            counts=pattern(gain, changes),
            edges=entries,
            queries=evidence(gain, changes, view),
        )


def record(experiment):
    result = []
    signatures = {
        (r["uid"], r["arm"]): r for r in json.loads((PUB / f"{experiment}_audits.json").read_text())
    }
    for uid in DEV:
        truth, _ = truth_for(uid)
        raw = {a: load(experiment, a, uid) for a in ("H", "AO2")}
        for arm, row in raw.items():
            proof = signatures[uid, arm]
            assert fingerprint(row["edges"]) == proof["edges"]
            assert fingerprint(row["accepted"]) == proof["seeds"]
        for view in VIEWS:
            result.extend(per_view(NAMES[uid], view, raw, truth))
        print(NAMES[uid], "direct changes checked", flush=True)
    write(PUB / f"indirect_edges_{experiment}.json", result)
