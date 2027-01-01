"""Audit expression support for implicit and explicit events on development data only.

Run after receipts are sealed. The fixed offer-based score is kept intact.
Neither the class search nor the solver imports the auxiliary observation join.
"""

from __future__ import annotations

import ast
import sys
from collections import Counter, defaultdict
from pathlib import Path

from scripts.s3 import agile_native as a
from scripts.v31.fp_dev_alignment import profile_inputs
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import DEV, ROOT, canonical
from scripts.v31.s3_panel import inputs, module
from scripts.v31.s3_tables import read
from scripts.v31.s3_truth import PANEL, position

from pythonstan.clients_and_eval.dynamic_truth_tracer import _lexical_scope
from pythonstan.clients_and_eval.masked_type_evaluator import _AnnotationStripper

KEEP = (ast.Call, ast.Attribute, ast.Subscript, ast.UnaryOp, ast.BinOp, ast.Compare)


def coordinates(old, new):
    stripped = ast.fix_missing_locations(_AnnotationStripper().visit(ast.parse(old)))
    goal = ast.parse(new)
    if ast.dump(stripped) != ast.dump(goal):
        return None
    return [
        (position(i), position(j))
        for i, j in zip(ast.walk(stripped), ast.walk(goal), strict=True)
        if isinstance(i, KEEP)
    ]


def index(root, masked):
    slots = defaultdict(list)
    counts = Counter()
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root)
        name = canonical(module(rel))
        if not (masked / rel).is_file():
            counts["missing_module"] += 1
            continue
        data = coordinates(f.read_bytes(), (masked / rel).read_bytes())
        if data is None:
            counts["unmatched_module"] += 1
            continue
        counts["mapped_module"] += 1
        for p, q in data:
            slots[name, p].append(q)
    return slots, counts


def matching(points, events):
    for c, pos, d in events:
        parts = c.split(".")
        matches = [
            loc
            for i in range(1, len(parts) + 1)
            for loc in points.get((".".join(parts[:i]), pos), ())
        ]
        if len(matches) == 1:
            line, h, x, y = matches[0]
            yield c, line, x, h, y, d


def gold(base, positions, u):
    assert u in DEV + PANEL
    if u in DEV:
        root = ROOT / "inputs/projects" / str(u)
        left, right = profile_inputs(u, positions)

        def view(one):
            return {
                (k, tuple(p), v) for k, entries in one.items() for v, line, p in entries if line > 0
            }

        events = view(left) & view(right)
    else:
        root = base / "source" / str(u)
        events = {
            (canonical(_lexical_scope(c)), tuple(p), canonical(_lexical_scope(d)))
            for c, line, *p, d in read(base / f"truth/{u}.json")["calls"]
            if line > 0
        }
    points, stats = index(root, inputs(base, u))
    out = set(matching(points, events))
    stats.update(both=len(events), coordinates=len(out))
    return out, stats


def layout(stage, probes, u):
    tape = read(probes / f"base{u}_full.json")
    signed = read(a.paths(stage, "s6c", u)[0])
    assert tape["uid"] == u and tape["mode"] == "full" and tape["schema"] == 617
    for key in ("raw", "edges"):
        assert tape[key] == signed[key]
    owners = {s: canonical(k) for s, k, *_ in tape["scopes"]}
    points = {int(i): (owners[s], *p) for i, (s, op, p) in tape["stmts"].items()}
    for site in signed["projection"]["sites"]:
        assert points[site["stmt"]] == (canonical(site["scope"]), *site["span"])
    return points


def match(positions, expr, edges, proof):
    export = {(canonical(c), canonical(d), line, p) for c, d, line, p in edges}
    by = defaultdict(set)
    for stmt, c, d, line, provenance, evt in proof:
        c, d = canonical(c), canonical(d)
        place = positions[stmt]
        assert place[0] == c and place[1] == line and stmt == evt["site"]
        if (*place, d) not in expr:
            continue
        flags = by[c, d]
        flags.add("span")
        if (c, d, line, provenance) in export:
            flags.add("same")
            if provenance == "Exact":
                flags.add("exact")
    return by


def collect(stage, positions, probes, u, arms):
    assert u in DEV + PANEL
    points = layout(stage, probes, u)
    expr, stats = gold(stage, positions, u)
    rows = {}
    for name, tag in arms.items():
        if tag == "s6c":
            continue
        p, q = a.paths(stage, tag, u)
        result = read(p)
        assert read(q)["receipt"] == digest(result)
        witness = read(stage / (tag + "_receipts") / f"{u}.json")
        assert digest(witness) == result["projection"]["witness"]["hash"]
        hits = match(points, expr, result["edges"], witness)
        rows[name] = dict(
            receipt=digest(result), matches={a.pair(u, k): sorted(v) for k, v in hits.items()}
        )
    print(u, dict(stats), {k: len(v["matches"]) for k, v in rows.items()}, flush=True)
    return dict(
        project=u,
        layout=digest(sorted(points.items())),
        reference=digest(sorted(expr)),
        stats=dict(stats),
        arms=rows,
    )


def named(which):
    assert which in a.SUBSETS
    return a.snapshot.PUB / f"scale3_agile_positions_{which}.json"


def audit(original, aux):
    assert aux["group"] == original["subset"]
    rows = []
    for cell, ref in zip(original["panels"], aux["panels"], strict=True):
        u = ref["project"]
        assert cell["project"] == u
        assert set(ref["arms"]) == set(a.STUDIES) - {"C"}
        for arm, v in ref["arms"].items():
            t = cell["treatments"][arm]
            assert t["receipt"] == v["receipt"]
            for flags in v["matches"].values():
                assert flags in (["span"], ["same", "span"], ["exact", "same", "span"])
            for view in a.VIEWS:
                delta = t["views"][view]["delta"]
                for metric in a.CORE:
                    gained = {k for k, z in delta.items() if z[metric] == 1 and z["hit"]}

                    def count(*keys, current=v, pairs=gained):
                        return sum(set(keys) <= set(current["matches"].get(k, ())) for k in pairs)

                    rows.append(
                        dict(
                            uid=u,
                            arm=arm,
                            view=view,
                            metric=metric,
                            gained=len(gained),
                            offered=sum(delta[k]["aligned"] for k in gained),
                            exact_span=count("span"),
                            line_and_span=count("same"),
                            exact_line_span=count("exact"),
                        )
                    )
    return rows


def main(which, paths=()):
    record = a.verify(read(a.named(which)))
    if paths:
        summary = [collect(*paths, u, a.STUDIES) for u in a.SUBSETS[which]]
        use(named(which), dict(group=which, panels=summary))
    rows = audit(record, read(named(which)))
    a.emit("agile_positions_" + which, rows, bool(paths))
    for r in rows:
        if r["view"] == "Production" and r["arm"] == "Guided":
            print(r)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or len(args) not in (1, 5):
        raise SystemExit("Use GROUP [--build STAGE POSITIONS PROBES]")
    assert len(args) == 1 or args[1] == "--build"
    main(args[0], tuple(map(Path, args[2:])))
