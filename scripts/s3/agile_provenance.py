"""Stratify declared witness paths by the source of their supporting statements.

A path through production code in the full build need not survive a library-only solve.
This audit is performed after publication. No route is chosen from trace labels.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import agile_native as n, agile_positions as align
from scripts.v31.s3_panel import driver


def signatures(u, points, proof):
    by = {}
    for stmt, c, d, _, provenance, e in proof:
        path = e["proof"]["path"]
        if provenance != "Exact":
            continue
        assert e["proof"]["request"] is None and e["proof"]["anchor"] is not None
        origin = e["proof"]["allocation"]
        assert path and origin is not None and path[-1]["site"] == stmt
        assert any(x["site"] == origin and x["operation"] == "allocation" for x in path)
        scope = points[origin][0]
        root = not driver(u, scope)
        pure = root and all(not driver(u, points[x["site"]][0]) for x in path)
        key = n.pair(u, (n.canonical(c), n.canonical(d)))
        row = by.setdefault(key, Counter())
        row.update(events=1, production_root=int(root), production_path=int(pure))
    return by


def rows(cell, stage, probes):
    u = cell["project"]
    points = align.layout(stage, probes, u)
    out = {}
    for label, tag in n.STUDIES.items():
        if label == "C":
            continue
        proof = n.read(stage / (tag + "_receipts") / f"{u}.json")
        cert = cell["treatments"][label]["certificate"]
        assert cert["proof"] == n.digest(proof)
        out[label] = dict(proof=cert["proof"], rows=signatures(u, points, proof))
    print("origins", u, flush=True)
    return dict(project=u, arms=out)


def named(which):
    assert which in n.SUBSETS
    return n.snapshot.PUB / f"scale3_agile_paths_{which}.json"


def audit(data, origins):
    assert data["subset"] == origins["group"]
    result = []
    for cell, record in zip(data["panels"], origins["panels"], strict=True):
        u = cell["project"]
        assert u == record["project"]
        assert set(record["arms"]) == set(n.STUDIES) - {"C"}
        for label, t in record["arms"].items():
            arm = cell["treatments"][label]
            assert t["proof"] == arm["certificate"]["proof"]
            roots = t["rows"]
            for v in roots.values():
                assert 0 <= v["production_path"] <= v["production_root"] <= v["events"]
            for view in n.VIEWS:
                d = arm["views"][view]["delta"]
                keys = [k for k, v in d.items() if v["hit"] and v["joint"] == 1]
                assert all(k in roots for k in keys)
                result.append(
                    dict(
                        uid=u,
                        arm=label,
                        view=view,
                        gains=len(keys),
                        production_root=sum(roots[k]["production_root"] > 0 for k in keys),
                        production_path=sum(roots[k]["production_path"] > 0 for k in keys),
                    )
                )
    return result


def main(which, paths=()):
    data = n.verify(n.read(n.named(which)))
    if paths:
        record = [rows(c, *paths) for c in data["panels"]]
        n.use(named(which), dict(group=which, panels=record))
    results = audit(data, n.read(named(which)))
    n.emit("agile_paths_" + which, results, bool(paths))
    print([r for r in results if r["view"] == "Production" and r["arm"] == "Guided"])


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or len(args) not in (1, 4):
        raise SystemExit("Use GROUP [--build STAGE PROBES]")
    assert len(args) == 1 or args[1] == "--build"
    main(args[0], tuple(map(Path, args[2:])))
