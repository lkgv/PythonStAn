"""Which observed source pairs survive when every queued item is visited?

This independent comparison uses the old, pre-guard solver throughout.
A witnessed candidate is a project-level pair. A line match is additional
site evidence, not proof of unique responsibility for that edge.
"""

from __future__ import annotations

from scripts.v31.budget_cases import at_coordinates, sites_for
from scripts.v31.budget_delta import Window, _check, _matching, quantify
from scripts.v31.native import DEV, NAMES, truth_for
from scripts.v31.native_report import COMMON, exact, fingerprint, instrumentation, valid

LIMITS = (60, 300)
VIEWS = ("Production", "All")


def extend(root, arm, uid, prior):
    if prior.record["local_budget"]["deferred"] == 0:
        return prior
    directory = "cpu3600" if uid == 17 else str((root / "cpu3600").resolve())
    # For an absolute root, load() resolves the actual file from the recorded directory.
    if uid == 17:
        return Window.read(directory, arm, uid, "All")
    from collections import Counter

    from scripts.v31.native import pairs
    from scripts.v31.native_report import load

    row = load(directory, arm, uid)
    q = row["local_budget"]
    assert q["cpu_limit_ms"] == 3600000 and q["scheduled"] == q["visited"] + q["deferred"]
    assert row["settled"] and not row["exhausted"] and "publication_guard" not in row
    return Window(
        row, pairs(row["edges"]), exact(row, "All"), Counter(q["deferred_stmt"]), pairs(row["raw"])
    )


def read(root, uid):
    groups = {}
    for arm in COMMON:
        short, long = [Window.read("cpu" + str(n), arm, uid, "All") for n in LIMITS]
        final = extend(root, arm, uid, long)
        _check(short, long)
        _check(long, final)
        for key in ("preset", "unary", "seeds", "max_queries"):
            assert short.record[key] == long.record[key] == final.record[key], key
        groups[arm] = [short, long, final]
    return groups


def timing(window):
    data = window.record
    return dict(
        limit=data["local_budget"]["cpu_limit_ms"] // 1000,
        accepted=fingerprint(data["accepted"]),
        edges=fingerprint(data["edges"]),
        types=fingerprint(data["types"]),
        raw=fingerprint(data["raw"]),
        exceptions=data["closed_failures"],
        perf=instrumentation(data),
    )


def sighting(row, pair, lines, static, policy):
    return dict(
        export=pair in row.edges,
        at=at_coordinates(row, pair, lines),
        exact=pair in row.evidence,
        raw=pair in row.raw,
        heuristic=pair in static.edges,
        policy=pair in policy.edges,
    )


def trajectory(groups, arm, truth):
    windows = groups[arm]
    before, middle, final = windows
    observed = set(_matching(before.record, "All", True)) & truth
    for pair in sorted(observed):
        loci = sites_for(before, final, pair)
        for q in loci:
            q["mid_pending"] = middle.deferred[q["stmt"]]
        lines = {q["line"] for q in loci}
        statuses = [
            sighting(v, pair, lines, h, a)
            for v, h, a in zip(windows, groups["H"], groups["A"], strict=True)
        ]
        yield dict(caller=pair[0], callee=pair[1], sites=loci, states=statuses)


def restrict(window, view):
    if view == "All":
        return window

    def keep(items):
        return {e for e in items if valid(view, e)}

    return Window(
        window.record, keep(window.edges), keep(window.evidence), window.deferred, window.raw
    )


def outcomes(windows, view, obs, h, policy):
    short, long, final = [restrict(w, view) for w in windows]
    reference = restrict(h, view)
    baseline = restrict(policy, view)
    return dict(
        deltas=[quantify(prev, final, view, obs, reference, baseline) for prev in (short, long)],
        ends=dict(
            hits=len(final.edges & obs),
            exports=len(final.edges),
            observed=sum(valid(view, e) for e in obs),
            exact_hits=len(final.evidence & obs),
            closed_typed=final.record["metrics"][view]["closed_typed"],
        ),
    )


def project(root, uid):
    windows = read(root, uid)
    truth, _ = truth_for(uid)
    groups = {}
    for arm in COMMON:
        policy = windows["A" if arm in ("A", "AO2") else "H"][-1]
        groups[arm] = dict(
            runs=[timing(w) for w in windows[arm]],
            paths=list(trajectory(windows, arm, truth)),
            results={v: outcomes(windows[arm], v, truth, windows["H"][-1], policy) for v in VIEWS},
        )
    print(
        NAMES[uid],
        sum(r["runs"][-1]["perf"]["deferred"] for r in groups.values()),
        "pending",
        flush=True,
    )
    return groups


def gather(root):
    data = {str(uid): project(root, uid) for uid in DEV}
    names = {
        f"{arm}/{uid}.json"
        for uid, group in data.items()
        if uid != "17"
        for arm, d in group.items()
        if d["runs"][-1]["limit"] == 3600
    }
    folder = root / "cpu3600"
    assert names == {str(f.relative_to(folder)) for f in folder.glob("*/*.json")}
    return data
