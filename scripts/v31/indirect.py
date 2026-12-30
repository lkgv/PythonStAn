"""Bounded endpoint queries on a fixed set of observed callers.

All paths are graph paths. Trace pairs can be combined across invocations.
The analyzer, selector and scheduler have no access to this client.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict

from scripts.v31.check_public import load as table
from scripts.v31.matched import ARMS
from scripts.v31.native import DEV, NAMES, pairs, truth_for, write
from scripts.v31.native_report import PUB, STANDARD, exact, fingerprint, load, pooled, ratio, valid
from scripts.v31.profile import csv_rows

DEPTHS = (3, 5)
VIEWS = ("Production", "All")
GROUP = ("arm", "view", "hops")
RELATIVE = ("matched_endpoints", "supported", "exact_supported", "unsupported")


def adjacency(edges):
    groups = defaultdict(set)
    for u, v in edges:
        groups[u].add(v)
    return dict(groups)


def levels(graph, source, excluded):
    """Mask direct observed endpoints only in the output, never during traversal."""
    seen = {source}
    front = {source}
    result = {}
    for hop in range(1, max(DEPTHS) + 1):
        front = {v for u in front for v in graph.get(u, ())} - seen
        seen.update(front)
        if hop in DEPTHS:
            result[hop] = seen - excluded - {source}
    return result


def projections(graph, observed, exact_edges):
    assert exact_edges <= graph
    return tuple(adjacency(g) for g in (graph, graph & observed, exact_edges & observed))


def answer(projectors, hop, truth):
    out, seen, exact = (results[hop] for results in projectors)
    assert exact <= seen <= out & truth
    return dict(
        matched_endpoints=out & truth,
        supported=seen,
        exact_supported=exact,
        unsupported=out - truth,
    )


def per_source(found, baseline, truth):
    supported, reference = found["supported"], baseline["supported"]
    x = dict(
        starts=1,
        indirect_starts=int(bool(truth)),
        reference=len(truth),
        predictions=len(found["matched_endpoints"]) + len(found["unsupported"]),
        shortcut_only=len(found["matched_endpoints"] - supported),
        origins_ahead=int(len(supported) > len(reference)),
        origins_behind=int(len(supported) < len(reference)),
        origins_different=int(supported != reference),
        origins_gained=int(bool(supported - reference)),
        origins_lost=int(bool(reference - supported)),
    )
    for k in RELATIVE:
        x[k] = len(found[k])
        x[k + "_gained"] = len(found[k] - baseline[k])
        x[k + "_lost"] = len(baseline[k] - found[k])
    return x


def evaluate(observed, graphs):
    rows = defaultdict(Counter)
    reference = adjacency(observed)
    readers = {a: projections(g, observed, e) for a, (g, e) in graphs.items()}
    for source, neighbors in reference.items():
        static = {}
        expected = levels(reference, source, neighbors)
        for arm in ("H", *(k for k in readers if k != "H")):
            maps = readers[arm]
            derived = [levels(m, source, neighbors) for m in maps]
            for hop in DEPTHS:
                truth = expected[hop]
                result = answer(derived, hop, truth)
                if arm == "H":
                    static[hop] = result
                rows[arm, hop].update(per_source(result, static[hop], truth))
    return rows


def read_graphs(experiment, uid, arms, signatures):
    data = {}
    for a in arms:
        row = load(experiment, a, uid)
        assert fingerprint(row["edges"]) == signatures[uid, a]["edges"]
        assert fingerprint(row["types"]) == signatures[uid, a]["types"]
        data[a] = row
    return data


def single_view(data, view, observed):
    graphs = {}
    for arm, row in data.items():
        graph = {e for e in pairs(row["edges"]) if valid(view, e)}
        graphs[arm] = (graph, exact(row, view))
    truth = {e for e in observed if valid(view, e)}
    return truth, graphs


def assemble(uid, data, view, observed, summary):
    truth, graphs = single_view(data, view, observed)
    counts = evaluate(truth, graphs)
    for arm, (edges, ex) in graphs.items():
        direct = summary[NAMES[uid], arm, view]
        check = (len(truth), len(edges), len(edges & truth), len(ex & truth))
        assert check == tuple(int(direct[k]) for k in ("observed", "exports", "hits", "exact_hits"))
        for hop in DEPTHS:
            yield dict(project=NAMES[uid], arm=arm, view=view, hops=hop, **counts[arm, hop])


def ratios(row):
    return dict(
        endpoint_recall_pct=ratio(row["matched_endpoints"], row["reference"], 100),
        supported_recall_pct=ratio(row["supported"], row["reference"], 100),
        exact_recall_pct=ratio(row["exact_supported"], row["reference"], 100),
        endpoint_share_pct=ratio(row["matched_endpoints"], row["predictions"], 100),
        unsupported_per_match=ratio(row["unsupported"], row["matched_endpoints"]),
    )


def record(experiment):
    arms = STANDARD if experiment == "native" else ARMS
    signatures = {
        (v["uid"], v["arm"]): v for v in json.loads((PUB / f"{experiment}_audits.json").read_text())
    }
    upfront = table(f"{experiment}_dev6.csv")
    summary = {(s["project"], s["arm"], s["view"]): s for s in upfront}
    assert len(signatures) == len(arms) * len(DEV)
    results = []
    evidence = {}
    for uid in DEV:
        raw = read_graphs(experiment, uid, arms, signatures)
        obs, _ = truth_for(uid)
        rows = [z for v in VIEWS for z in assemble(uid, raw, v, obs, summary)]
        evidence[str(uid)] = dict(
            observation_digest=fingerprint(sorted(obs)),
            graphs={a: signatures[uid, a]["edges"] for a in arms},
            counts=fingerprint(rows),
        )
        results.extend(rows)
        print(NAMES[uid], len(rows), "indirect results", flush=True)
    csv_rows(PUB / f"indirect_{experiment}.csv", pooled(results, GROUP, ratios))
    write(PUB / f"indirect_{experiment}.json", evidence)
