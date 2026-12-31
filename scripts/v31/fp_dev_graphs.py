"""Outcome-only clients for paired Pyxis experiments. Require paired input verification first."""
from __future__ import annotations

from collections import Counter

from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro_scores import workload
from scripts.v31.indirect import evaluate, single_view
from scripts.v31.fp_native_support import bridge, signed, support_counts
from scripts.v31.native import canonical
from scripts.v31.native_report import relative, valid
from scripts.v31.profile import site_widths


def anchor_sets(row, view):
    """Count seed atoms separately from native and client support on the same statement."""
    sites = {}
    for x in row["receiver"]["items"]:
        key = (x["scope"], x["stmt"], x["callee"])
        assert key not in sites
        sites[key] = x
    accepted = []
    for caller, line, sid, _, target, ok, *source in row["accepted"]:
        tag = canonical(caller), canonical(target)
        if not ok or not valid(view, tag):
            continue
        x = sites.get((tag[0], sid, tag[1]))
        if source == ["source"]:
            assert x is not None and x["line"] == line
        accepted.append((tag, line, sid, source == ["source"], x))
    return accepted


def attribution(rows, source, published, raw):
    return dict(
        at_line=sum((*key, line) in published for key, line, *_ in rows),
        raw_line=sum((*key, line) in raw for key, line, *_ in rows),
        source_native=sum(bool(r[-1]["raw"]) for r in source),
        source_line=sum((*r[0], r[1]) in published for r in source),
        source_native_line=sum(bool(r[-1]["raw"]) and (*r[0], r[1]) in published for r in source),
    )


def seeds(row, view, graph, truth):
    rows = anchor_sets(row, view)
    proposed = {key for key, *_ in rows}
    source = [r for r in rows if r[3]]
    selected = {key for key, *_ in source}
    published = {(canonical(u), canonical(v), line) for u, v, line, _ in row["edges"]}
    raw = {(canonical(u), canonical(v), line) for u, v, line, _ in row["raw"]}
    return dict(
        accepted=len(rows), statements=len({r[2] for r in rows}), distinct=len(proposed),
        published=len(proposed & graph), witnessed=len(proposed & truth),
        matched=len(proposed & graph & truth), source_atoms=len(source),
        source_pairs=len(selected), source_published=len(selected & graph),
        source_matched=len(selected & graph & truth),
        **attribution(rows, source, published, raw),
    )


def scores(edges, exact, truth):
    assert exact <= edges
    return dict(observed=len(truth), exports=len(edges), hits=len(edges & truth),
                exact_exports=len(exact), exact_hits=len(exact & truth),
                unsupported=len(edges - truth), exact_unsupported=len(exact - truth))


def change(arm, pairs_by_arm, truth, reference="P0"):
    g, x = pairs_by_arm[arm]
    o, e = pairs_by_arm[reference]
    d = relative(g, o, truth)
    d.update({"exact_" + k: v for k, v in relative(x, e, truth).items()})
    d["promotions"] = len(((x - e) & truth) & o)
    d["demotions"] = len(((e - x) & truth) & g)
    return d


def events(graphs, truth, row, rival, control):
    """No provenance inference from overlap. A seed and an exact support can coexist."""
    if rival not in graphs or control not in graphs:
        return
    r, x = graphs[rival]
    s, e = graphs[control]
    links = {(canonical(q), canonical(t)) for _, _, q, t, _, ok in row["dispatch"]["supported"] if ok}
    for u, v in sorted((r ^ s) | (x ^ e)):
        k = u, v
        yield dict(caller=u, callee=v, witnessed=k in truth, before=k in s, after=k in r,
                   prior_exact=k in e, now_exact=k in x, receipt=k in links)


def direct(rows, view, truth, current, include_paths=True):
    supporting, graphs = single_view(rows, view, truth)
    extra, other = single_view(rows, view, current)
    assert graphs == other
    # The shared reporter takes 'H' as its static arm. The locked reference here is P0.
    controls = {"H" if a == "P0" else a: g for a, g in graphs.items()}
    paths = evaluate(supporting, controls) if include_paths else {}
    results = {}
    native = {a: bridge(row, view) for a, row in rows.items()}
    for a, (g, e) in graphs.items():
        proof = native[a]
        assert proof["exported"] == g and proof["exact"] == e
        raw = rows[a]
        widths = list(site_widths(raw, lambda edge: valid(view, edge)).values())
        result = dict(
            graph=scores(g, e, supporting), cpython=scores(g, e, extra),
            support=support_counts(proof, supporting), checked=support_counts(proof, extra),
            movement=signed(native["P0"], proof, supporting),
            consulted=signed(native["P0"], proof, extra),
            observed_joint=len(supporting & extra), digests=[digest(sorted(s))
                for s in (supporting, extra, g, e)], change=change(a, graphs, supporting),
            seeds=seeds(raw, view, g, supporting), lines=len(widths),
            total_width=sum(map(len, widths)), max_width=max(map(len, widths), default=0),
        )
        if paths:
            result["paths"] = {str(h): paths["H" if a == "P0" else a, h] for h in (3, 5)}
        results[a] = result
    changes = list(events(graphs, supporting, rows["L"], "L", "P0"))
    for event in changes:
        key = event["caller"], event["callee"]
        event.update(witnessed_now=key in extra, earlier_native=key in native["P0"]["joint"],
                     now_native=key in native["L"]["joint"], dual=key in native["L"]["dual"])
    return results, changes


def resource(row):
    info = workload(row)
    ac = row["activation"]
    info.update(
        global_steps=next((dict(v) for tag, v in row.get("phase_counts", ()) if tag == "solve"), None),
        treatment=row["arm"], pre_collapse=row["domain"]["before"],
        roles=row.get("native_roles", {}), ballots=row.get("ballots", {}),
        choices=Counter(i[2] for i in row.get("selection", [])),
        strategy=row.get("advice", {}), changed_scopes=len(row["changed"]),
        frames=row["frames"], actions=row["stats"], receiver=row["receiver"]["counts"],
        contracts=row["dispatch"]["counters"], methods=Counter(k for k, _ in row["methods"]),
        refinements=row["events"].get("apply_refinement", 0),
        partitions=ac.get("galois_partitions_applied", 0),
        cpu_limit_ms=(row["local_budget"] or {}).get("cpu_limit_ms"),
        cpu_used_ms=(row["local_budget"] or {}).get("cpu_used_ms"),
        total_s=row["total_s"],
        settled=row["settled"], operator=digest(row["accepted"]),
        received=digest(row["received"]),
    )
    return info
