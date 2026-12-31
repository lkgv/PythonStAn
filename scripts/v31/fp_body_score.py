"""Private score join for the two new interventions and one read-only interpretation.

Only this process opens labels. Its source-only predictions are made on inputs
that were solved and signed before the join, with no call into untrusted code.
"""
from __future__ import annotations

import json
import sys
from dataclasses import asdict

from pythonstan.clients_and_eval.body_events_v31 import body_entries
from scripts.v31.descriptor_trials import normalized
from scripts.v31.fp_domain import digest
from scripts.v31.fp_generator_measure import FILE, MAIN, MICRO, ROOT, frontend, inputs, measure, result
from scripts.v31.fp_micro_views import EntryQuery
from scripts.v31.fp_native_support import bridge, lines
from scripts.v31.native import dyn, pairs, write
from scripts.v31.runtime_inclusion import exit_sites


def relations(query, row):
    graphs = query.apply(row)[0]
    view = body_entries(query.text, graphs["entry"], lines(row["edges"], "All", None))
    assert view.direct == graphs["entry"]
    tools = bridge(row, "All")
    return dict(
        native=graphs["native"], raw=tools["raw"], exact=tools["exact"], joint=tools["joint"],
        entry=graphs["entry"], events=graphs["events"], bodies=view.pairs,
    ), dict(
        scheduled=[asdict(k) for k in view.scheduled],
        secondary=[asdict(k) for k in view.secondary],
    )


def scored(case, row, query, table, model, exits, gold):
    graphs, changes = relations(query, row)
    base = measure(table, case, gold, row, query, model, exits)
    for k, graph in graphs.items():
        views = base["views"]
        if k in views:
            assert views[k]["digest"] == digest(sorted(graph))
        else:
            views[k] = result(table, case, gold, graph)
    assert base["raw_hits"] == views["raw"]["whole_tp"]
    assert base["exact"] == views["exact"]["whole_tp"]
    assert normalized(table, graphs["joint"]) <= normalized(table, graphs["raw"])
    data = dict(base, changes=changes, domain=row["domain"], raw=digest(row["raw"]),
                source=row["source_sha256"], types_hash=digest(row["types"]),
                reach_hash=digest(row["projection"]["functions"]),
                removed=len(row["projection"]["functions"]["withdrawn"]))
    return data


def case_score(case, recipe, variants, fixes):
    uid = case.case_id
    raw, display = inputs(recipe, uid, fixes, variants)
    baseline = json.loads((MICRO / "B" / (uid + ".json")).read_text())
    with dyn.isolated_case_workspace(case) as root:
        query = EntryQuery(root, baseline)
        model = frontend(root)
        table = dyn.build_case_symbol_table(root)
        exits = exit_sites(model)
        gold = normalized(table, pairs(case.exact_call_edges))

        def score(rows):
            return {k: scored(case, r, query, table, model, exits, gold) for k, r in rows.items()}

        return dict(
            uid=uid, recipe=recipe, source=baseline["source_sha256"], category=case.category,
            truth=sorted(gold), arms=score(raw), display=score(display), query=query.record(),
        )


def run(recipe, variants=MAIN, folder="body", selected=()):
    assert recipe in ("both", "corrected", "unified", "rebound", "identity", "bounded", "scan", "joint", "joint_scan", "scale")
    cases = dyn.discover_pydysem_cases()
    fixes = json.loads(FILE.read_text())
    assert len(fixes) == 14
    total = 0
    for i, case in enumerate(cases, start=1):
        if selected and case.case_id not in selected:
            continue
        data = case_score(case, recipe, variants, fixes)
        write(ROOT / recipe / folder / (case.case_id + ".json"), data)
        total += len(data["arms"]) + len(data["display"])
        if i % 20 == 0:
            print(i, total, data["uid"], flush=True)
    if variants == MAIN and not selected:
        assert total == 1496


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["both"], ["corrected"], ["unified"], ["rebound"], ["identity"], ["bounded"], ["scan"], ["joint"], ["joint_scan"], ["scale"]):
        raise SystemExit("Specify both, corrected, unified, rebound, identity, bounded, scan, joint, joint_scan or scale with assertions enabled")
    run(sys.argv[1])
