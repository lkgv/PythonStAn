"""Separate unbound argument mismatch, missing native pairs and final export losses."""

import sys
from collections import defaultdict
from itertools import chain

from scripts.v31.native import DEV, NAMES, ROOT, canonical, pairs, truth_for
from scripts.v31.native_report import PUB, load
from scripts.v31.profile import csv_rows, prod

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.calls_v31 import _binding, admit, shape_matches


def classify(lens, positions, caller, line, callee):
    fn = lens.defs[callee]
    flags = set()
    for site in positions[caller, line]:
        if not admit(site, callee, lens).accepted:
            continue
        node = site.node
        named = tuple(kw.arg for kw in node.keywords)
        if not _binding(fn, site, lens):
            flags.add("plain")
        elif shape_matches(fn.node.args, len(node.args), named):
            flags.add("receiver flexible arity")
        else:
            flags.add("receiver required for arity")
    return next(iter(flags)) if len(flags) == 1 else "ambiguous"


def categories(lens, snapshot):
    positions = defaultdict(list)
    for site in lens.calls.values():
        positions[site.location].append(site)
    by_pair = defaultdict(set)
    for row in snapshot["accepted"]:
        if not row[5] or row[6:] != ["source"]:
            continue
        caller, callee = canonical(row[0]), canonical(row[4])
        if prod((caller, callee)):
            by_pair[caller, callee].add(classify(lens, positions, caller, row[1], callee))
    grouped = defaultdict(set)
    for edge, labels in by_pair.items():
        label = next(iter(labels)) if len(labels) == 1 else "mixed"
        grouped[label].add(edge)
    return grouped


def count(edges, raw, graph, observed, queued):
    witness = edges & observed
    return dict(
        accepted=len(edges),
        raw=len(edges & raw),
        published=len(edges & graph),
        witnessed=len(witness),
        witnessed_raw=len(witness & raw),
        witnessed_exported=len(witness & graph),
        export_filter=len((witness & raw) - graph),
        absent_both=len(witness - raw - graph),
        absent_deferred=len((witness - raw - graph) & queued),
    )


def run(uid, arm, experiment, index):
    r = load(experiment, arm, uid)
    groups = categories(index, r)
    raw, graph = pairs(r["raw"]), pairs(r["edges"])
    obs, _ = truth_for(uid)
    deferred = set((r.get("local_budget") or {}).get("deferred_stmt", []))
    queued = {
        (canonical(x[0]), canonical(x[4]))
        for x in r["accepted"]
        if x[2] in deferred and x[6:] == ["source"]
    }
    groups["all"] = set(chain.from_iterable(groups.values()))
    for label in sorted(groups):
        yield dict(
            project=NAMES[uid],
            arm=arm,
            mechanism=label,
            **count(groups[label], raw, graph, obs, queued),
        )


def main(exp):
    table = []
    for uid in DEV:
        lens = Lens(ROOT / f"runs/v31/masked/{uid}")
        for arm in ("S2", "O2", "AO2"):
            table.extend(run(uid, arm, exp, lens))
    keyset = sorted({(r["arm"], r["mechanism"]) for r in table})
    for arm, category in keyset:
        chosen = [r for r in table if r["arm"] == arm and r["mechanism"] == category]
        row = {k: sum(r[k] for r in chosen) for k in list(table[0])[3:]}
        print(arm, category, *row.values())
        table.append(dict(project="Dev-6", arm=arm, mechanism=category, **row))
    csv_rows(PUB / f"{exp}_binding.csv", table)


if __name__ == "__main__":
    for cohort in sys.argv[1:] or ["native"]:
        if cohort not in {"native", "cpu60", "cpu300", "fixed"}:
            raise ValueError(cohort)
        main(cohort)
