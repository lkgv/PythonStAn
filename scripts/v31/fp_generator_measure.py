"""Outcome join for new native support. Never imported by the blind runner."""
from __future__ import annotations

import json
import sys

from scripts.v31.descriptor_trials import normalized
from scripts.v31.fp_dev_receipts import filtered
from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro import MICRO
from scripts.v31.fp_micro_interventions import FILE, MAIN, REPAIRED, ROOT
from scripts.v31.fp_micro_scores import frontend, result, state
from scripts.v31.fp_micro_views import EntryQuery
from scripts.v31.fp_native_support import bridge
from scripts.v31.fp_pairs import check_plans, fidelity, read
from scripts.v31.native import dyn, pairs, write
from scripts.v31.runtime_inclusion import exit_sites

LEGACY_VIEWS = ("native", "entry", "events")


def checked(recipe, uid, stage="original", arms=MAIN):
    data = read(ROOT / recipe / stage, uid, arms)
    for r in data.values():
        assert r["recipe"] == recipe and r["corrected_display"] == (stage == "display")
        assert r["settled"] and not r["exhausted"]
        for k in ("before", "after"):
            assert r["reach"][k].items() <= r["projection"]["functions"][k].items()
    return data


def inputs(recipe, uid, fixes, arms):
    prior = read(MICRO, uid, arms)
    data = checked(recipe, uid, arms=arms)
    for arm in arms:
        for key in ("source_sha256", "entry", "roles_sha256", "selection_sha256", "queries_sha256"):
            assert data[arm][key] == prior[arm][key], (uid, arm, key)
    if "P0" in data and "L" in data:
        check_plans(data)
    changed = tuple(a for a in arms if a in REPAIRED)
    if uid not in fixes or not changed:
        return data, {}
    display = checked(recipe, uid, "display", changed)
    for arm in display:
        for key in ("source_sha256", "entry", "roles_sha256", "queries_sha256"):
            assert data[arm][key] == display[arm][key]
    fidelity(dict(data, **display))
    return data, display


def measure(table, case, gold, row, query, model, exits):
    p = row["projection"]
    graphs, evidence = query.apply(row)
    base = state(case, row, p["functions"], graphs, evidence, model, exits, table, gold)
    provenance = bridge(row, "All")
    for tag in ("raw", "joint", "linked"):
        base["views"][tag] = result(table, case, gold, provenance[tag])
    joint = normalized(table, provenance["joint"])
    assert joint <= normalized(table, provenance["exact"])
    current = base["reach"][base["reach"]["current"]]
    c = base["work"]
    return dict(
        views={k: base["views"][k] for k in (*LEGACY_VIEWS, "joint")},
        raw_hits=base["views"]["raw"]["whole_tp"],
        linked=base["views"]["linked"]["whole_tp"],
        exact=base["exact_hits"], exact_exports=base["exact_exports"],
        publication=digest([row["raw"], row["edges"], row["types"], p["functions"]]),
        targets=filtered(p, "functions"), proof=digest(base["changes"]),
        negative=dict(filtered(current, "unclassified"), missing=base["reach"]["outside_functions"]),
        types=base["type_audit"]["counts"], timing=c["timing"],
        count=c["applied"], proposed=c["attempts"], received=digest(row["received"]),
        policy=c["pair"], operator=digest(row["accepted"]), frames=row["frames"],
    )


def outcome(case, data, display, recipe):
    with dyn.isolated_case_workspace(case) as root:
        first = json.loads((MICRO / "B" / (case.case_id + ".json")).read_text())
        query = EntryQuery(root, first)
        model = frontend(root)
        table = dyn.build_case_symbol_table(root)
        exits = exit_sites(model)
        gold = normalized(table, pairs(case.exact_call_edges))
        def evaluate(rows):
            return {a: measure(table, case, gold, record, query, model, exits)
                    for a, record in rows.items()}
        return dict(
            uid=case.case_id, category=case.category, recipe=recipe, reference=len(gold),
            truth=digest(sorted(gold)), arms=evaluate(data), display=evaluate(display),
            invocation=query.record(),
        )


def run(recipe, arms, select=()):
    fixes = json.loads(FILE.read_text())
    rows = []
    for case in dyn.discover_pydysem_cases():
        uid = case.case_id
        if select and uid not in select:
            continue
        data, display = inputs(recipe, uid, fixes, arms)
        r = outcome(case, data, display, recipe)
        rows.append(r)
        for component, group in (("original", r["arms"]), ("display", r["display"])):
            for arm, item in group.items():
                loc = ROOT / recipe / "scores" / component / arm / (uid + ".json")
                write(loc, dict(filtered(r, "arms", "display"), result=item))
        if len(rows) % 20 == 0:
            print(recipe, len(rows), uid, flush=True)
    assert len(rows) == (len(select) if select else 160)
    return rows


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["corrected"], ["both"]):
        raise SystemExit("Select corrected or both. Assertions must be enabled")
    run(sys.argv[1], MAIN)
