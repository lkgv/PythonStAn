"""Audit proof-owned call edges on native statement identities.

Use recorded span labels for expression checks and the separately sorted pair
labels for joint hits. A published exact edge can coexist with open alternatives.
A single graph pair can also be supported at several different statements.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import lines
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_extract import identities
from scripts.v31.s3_graph import included
from scripts.v31.s3_results import compact, identifies
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import collect, emit
from scripts.v31.s3_type_scores import reference

BUNDLE = PUB / "scale3_dispatch_sites.json"
COMPARATORS = ("B", "P0", "NoV", "-V", "L", "Scan")


def extract(row, source, labels, expressions):
    assert digest(source) == row["receipt"]
    assert digest(sorted(labels)) == row["label_order"]
    sites = {r["stmt"]: r for r in source["projection"]["sites"]}
    actual = lines(source["raw"]) & lines(source["edges"])
    for owner, stmt, caller, target, line in row["execution"]["proof"]["linked"]:
        info = sites[stmt]
        assert (caller, target, line) in actual
        assert caller == info["scope"] and line == info["span"][0]
        assert [owner, target] in info["owned"] and target in info["exact"]
        fields = ("span", "closed", "anchor", "opaque", "exact", "heuristic", "mono")
        witness = (caller, *info["span"], target) in expressions
        yield dict(owner=owner, stmt=stmt, caller=caller, target=target, line=line, expression=witness,
                   pair=labels.get((caller, target)), **{k: info[k] for k in fields})


def acquire(group, base, tag, folder):
    selected = [r for r in group["arms"] if r["k"] == 200 and r["execution"]["proof"]["linked"]]
    if not selected:
        return {}
    u, m = group["uid"], group["mode"]
    obs = reference(base, u, m, {}, folder)
    labels = identities(obs["trace"]["both"])
    proof = {}
    for r in selected:
        data = json.loads(filename(base, tag, m, u, r["label"], r["k"]).read_bytes())
        proof[r["receipt"]] = list(extract(r, data, labels, obs["expression"]))
    return proof


def signature(record):
    return [record[k] for k in ("owner", "stmt", "caller", "target", "line")]


def viewable(r, view, records):
    return [item for item in records
            if all(included(r["uid"], view, item[k]) for k in ("caller", "target"))]


def validate(r, view, records):
    scores = r["views"][view]
    assert sorted({it["pair"] for it in records if it["pair"] is not None}) == scores["hits"]["linked"]
    links = {(it["caller"], it["target"]) for it in records}
    assert len(links) == scores["values"]["linked"]
    for it in records:
        assert it["line"] == it["span"][0] and it["target"] in it["exact"]
        assert it["closed"] == (it["stmt"] in scores["sites"]["closed"])
        assert it["mono"] == (it["stmt"] in scores["sites"]["mono"])
        if it["mono"]:
            assert not it["heuristic"] and it["closed"] and len(it["exact"]) == 1
    by = Counter(it["owner"] for it in records if it["expression"])
    assert all(scores["sites"]["expression_links"].get(k, 0) >= v for k, v in by.items())


def compare(r, view, records, control):
    prior = control["views"][view]
    here = r["views"][view]
    assert prior["sites"]["layout"] == here["sites"]["layout"]
    before = set(prior["hits"]["joint"])
    retained = {x["pair"] for x in records if x["pair"] is not None}
    assert retained <= set(here["hits"]["joint"])
    added = retained - before
    old = set(prior["sites"]["mono"])
    newly_single = {x["stmt"] for x in records if x["mono"]} - old
    observed = [x for x in records if x["expression"]]
    return dict(**identifies(r), view=view, control=control["label"], owned_edges=len(records),
                statements=len({x["stmt"] for x in records}), distinct_pairs=here["values"]["linked"],
                witnessed_pairs=len(retained), new_witnessed_pairs=len(added),
                expression_hits=len({(x["caller"], *x["span"], x["target"]) for x in observed}),
                open_statements=len({x["stmt"] for x in records if not x["closed"]}),
                new_singletons=len(newly_single), new_pair_indices=compact(sorted(added)))


def effects(groups, ledger):
    seen = set()
    for g in groups:
        roles = {r["label"]: r for r in g["arms"] if r["k"] == 200}
        for r in roles.values():
            data = ledger.get(r["receipt"], [])
            assert [signature(q) for q in data] == r["execution"]["proof"]["linked"]
            if data:
                seen.add(r["receipt"])
            for view in r["views"]:
                rows = viewable(r, view, data)
                validate(r, view, rows)
                for comp in COMPARATORS:
                    if comp in roles and comp != r["label"] and r["label"] in ("-V", "L", "Scan"):
                        yield compare(r, view, rows, roles[comp])
    assert seen == set(ledger)


def flatten(groups, ledger):
    for g in groups:
        for r in g["arms"]:
            if r["k"] != 200:
                continue
            for item in ledger.get(r["receipt"], []):
                values = {k: compact(v) if isinstance(v, list) else v for k, v in sorted(item.items())}
                yield dict(**identifies(r), receipt=r["receipt"], **values)


def release(groups, args):
    if args:
        results = {}
        for group in groups:
            results.update(acquire(group, *args))
        write(BUNDLE, results)
    records = json.loads(BUNDLE.read_bytes())
    emit("dispatch_deltas", effects(groups, records), bool(args))
    emit("dispatch_sites", flatten(groups, records), bool(args))


if __name__ == "__main__":
    if not __debug__ or (sys.argv[1:] and (len(sys.argv) != 5 or sys.argv[1:3] != ["--build", "s2r"])):
        raise ValueError("Use --build s2r STAGING TYPE_FOLDER or no arguments")
    options = (Path(sys.argv[3]), sys.argv[2], Path(sys.argv[4])) if sys.argv[1:] else ()
    release(collect(), options)
