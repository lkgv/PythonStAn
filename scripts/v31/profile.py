"""Residual profiler. Observations are private to scoring, never consulted by a policy."""

import ast
import collections
import csv
import hashlib
import json

from scripts.v31.native import ART, DEV, NAMES, ROOT, canonical, is_test, pairs, truth_for, write


def index(root):
    result = {}

    def walk(name, body):
        for n in body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = name + "." + n.name
                result[q] = n
                walk(q, n.body)
            elif isinstance(n, ast.If):
                walk(name, n.body + n.orelse)

    for p in sorted(root.rglob("*.py")):
        mod = canonical(
            ".".join(p.relative_to(root).with_suffix("").parts).removesuffix(".__init__")
        )
        tree = ast.parse(p.read_bytes())
        result[mod] = tree
        walk(mod, tree.body)
    return result


def signature(node, target):
    """Descriptive AST signatures, not claims about the unique causal mechanism."""
    suffix = target.rsplit(".", 1)[-1]
    if node is None:
        return "caller not aligned"
    if suffix in ("__new__", "__init__"):
        return "construction"
    if suffix.startswith("__") and suffix.endswith("__"):
        return "implicit protocol"
    if suffix.startswith("<"):
        return "anonymous or comprehension"
    nodes = list(ast.walk(node))
    calls = [x for x in nodes if isinstance(x, ast.Call)]
    return call_pattern(nodes, calls, suffix)


def call_pattern(nodes, calls, suffix):
    if any(isinstance(c.func, ast.Attribute) and c.func.attr == suffix for c in calls):
        return "explicit method"
    if any(isinstance(c.func, ast.Name) and c.func.id == suffix for c in calls):
        return "direct named call"
    tails = {ast.unparse(c.func).split(".")[-1] for c in calls}
    return residual_pattern(tails, nodes, calls)


def residual_pattern(tails, nodes, calls):
    if tails & {"getattr", "methodcaller", "attrgetter", "import_module", "__import__"}:
        return "reflective lookup"
    if any(isinstance(x, ast.Subscript) for x in nodes):
        return "container lookup"
    if any(isinstance(x, (ast.For, ast.While, ast.comprehension)) for x in nodes):
        return "loop or comprehension"
    if any(isinstance(c.func, ast.Call) for c in calls):
        return "returned callable"
    if any(isinstance(c.func, ast.Name) for c in calls):
        return "callback or alias"
    return "indirect or implicit"


def prod(edge):
    return not any(is_test(x) for x in edge[:2])


def reach(edges, roots, hops):
    adj = collections.defaultdict(set)
    for a, b in edges:
        adj[a].add(b)
    n = 0
    for start in roots:
        visited = {start}
        front = {start}
        for _ in range(hops):
            front = {b for a in front for b in adj.get(a, ())} - visited
            visited.update(front)
        n += len(visited) - 1
    return n


def metrics(raw, truth, production, roots=()):
    def ok(e):
        return not production or prod(e)

    edges = pairs(raw["edges"])
    edges = {e for e in edges if ok(e)}
    exact = {e for e in pairs([x for x in raw["edges"] if x[3] == "Exact"]) if ok(e)}
    obs = {e for e in truth if ok(e)}
    types = [t for t in raw["types"] if not production or not is_test(t[0])]
    widths = site_widths(raw, ok)
    return summary(edges, exact, obs, widths, types, roots)


def site_widths(raw, ok):
    widths = collections.defaultdict(set)
    for u, v, line, _ in raw["edges"]:
        if ok((u, v)):
            widths[canonical(u), line].add(canonical(v))
    return widths


def summary(edges, exact, obs, widths, types, roots):
    types_with = [t for t in types if t[3]]
    hits = edges & obs
    return dict(
        exports=len(edges),
        hits=len(hits),
        observed=len(obs),
        exact_hits=len(exact & obs),
        recall_pct=round(100 * len(hits) / max(len(obs), 1), 4),
        observed_share_pct=round(100 * len(hits) / max(len(edges), 1), 4),
        unwitnessed=len(edges - hits),
        bloat_per_hit=round(len(edges) / len(hits), 4) if hits else None,
        sites=len(widths),
        mean_width=round(sum(map(len, widths.values())) / max(len(widths), 1), 4),
        narrow_sites=sum(len(v) <= 2 for v in widths.values()),
        typed=len(types_with),
        closed_typed=sum(not t[-1] for t in types_with),
        open_records=sum(t[-1] for t in types),
        typed_width_sum=sum(len(t[3]) for t in types_with),
        reach3=reach(edges, roots, 3),
        reach5=reach(edges, roots, 5),
    )


def csv_rows(p, rows):
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def run():
    base = ART / "stage0/Target-1B/macro"
    rows = []
    missing = []
    buckets = collections.Counter()
    blocked = collections.Counter()
    failures = []
    profile = []
    for uid in DEV:
        project(uid, base, rows, buckets, missing, blocked, failures, profile)
    finish(base, rows, buckets, missing, blocked, failures, profile)


def project(uid, base, rows, buckets, missing, blocked, failures, profile):
    x = json.loads((base / f"{uid}.json").read_text())
    symbols = index(ROOT / f"runs/v31/masked/{uid}")
    truth, _ = truth_for(uid)
    roots = sorted({u for u, v, *_ in x["edges"] if not is_test(u)})
    for production in (True, False):
        m = metrics(x, truth, production, roots)
        rows.append(
            dict(
                project=NAMES[uid],
                view="Production" if production else "All",
                **m,
                solver_s=x["solver_s"],
                exhausted=x["exhausted"],
                settled=x["settled"],
            )
        )
    for caller, callee in sorted(truth - pairs(x["edges"])):
        fn = symbols.get(caller.replace(".<locals>.", "."))
        idiom = signature(fn, callee)
        is_prod = prod((caller, callee))
        if is_prod:
            buckets[idiom] += 1
        missing.append(
            dict(
                uid=uid,
                caller=caller,
                callee=callee,
                prod=is_prod,
                pattern=idiom,
                callee_resolved=callee.replace(".<locals>.", ".") in symbols,
                source_line=getattr(fn, "lineno", None),
            )
        )
    for mod, scope, var, tags, op in x["types"]:
        if is_test(mod) or not op:
            continue
        sym = canonical(mod + "." + scope).replace(".<locals>.", ".")
        blocked[signature(symbols.get(sym), var)] += 1
    verdict_profile(uid, x, truth, profile, failures)


def verdict_profile(uid, x, truth, profile, failures):
    verdicts = {canonical(k): v for k, v in x["unified_verdicts"].items()}
    aligned = {u for e in truth for u in e} & set(verdicts)
    neg = sorted(u for u in aligned if verdicts[u] == "CERTIFIED_UNREACHABLE")
    for name in neg:
        failures.append(
            dict(project=NAMES[uid], site=name, kind="R10 false silence", arm="Target-1B")
        )
    for d in x["closed_failures"]:
        failures.append(
            dict(project=NAMES[uid], site=".".join(d["site"]), kind="inclusion", arm="Target-1B")
        )
    profile.append(
        dict(
            project=NAMES[uid],
            unified_r10=x["unified_native_r10"],
            aligned_executed=len(aligned),
            aligned_false_silences=neg,
            inclusion=x["inclusion"],
            masked_source_sha256=hashlib.sha256(
                (ART / f"stage0/source/{uid}.json").read_bytes()
            ).hexdigest(),
        )
    )


def finish(base, rows, buckets, missing, blocked, failures, profile):
    for p in sorted((base.parent / "micro").glob("*.json")):
        r = json.loads(p.read_text())
        for name in r["r10"]["false_silences"]:
            failures.append(
                dict(project=p.stem, site=name, kind="R10 false silence", arm="Target-1B")
            )
    out = ART / "stage0"
    csv_rows(out / "native_metrics.csv", rows)
    csv_rows(out / "residuals.csv", missing)
    csv_rows(out / "native_failures.csv", failures)
    write(
        out / "anatomy.json",
        dict(
            missed_pairs=buckets.most_common(),
            open_location_contexts=blocked.most_common(),
            native=profile,
        ),
    )
    print("Production misses", buckets.most_common())
    print("Open locations", blocked.most_common())
    print("Native failures", len(failures))
    for view in ("Production", "All"):
        print(
            view,
            {
                k: sum(r[k] for r in rows if r["view"] == view)
                for k in (
                    "hits",
                    "observed",
                    "exports",
                    "exact_hits",
                    "closed_typed",
                    "open_records",
                )
            },
        )


if __name__ == "__main__":
    run()
