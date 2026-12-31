"""Join the signed isolated programs to the independent graph and type reference."""
from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import asdict

from pythonstan.clients_and_eval import state_inclusion_auditor as sia
from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.gates.finite_extended_v31 import scalar_digest
from scripts.v3.arms import configuration
from scripts.v31.descriptor_trials import normalized
from scripts.v31.fp_domain import digest
from scripts.v31.fp_all_functions import reach_table
from scripts.v31.fp_matrix import MAIN
from scripts.v31.fp_micro import MICRO
from scripts.v31.fp_micro_views import EntryQuery, VIEWS
from scripts.v31.fp_pairs import read
from scripts.v31.fp_signature_replay import DEST
from scripts.v31.fp_silence import summarise
from scripts.v31.native import dyn, pairs, write
from scripts.v31.native_report import PUB
from scripts.v31.runtime_inclusion import exit_sites, one, records_for

RESULT = PUB / "coupled_micro.json"
ARM = (*MAIN, "signature")
GRAPH = ("tp", "fp", "fn", "whole_tp", "whole_fp", "whole_fn", "decoy_fp", "wild_caller_fp")


def frontend(root):
    cfg = configuration("H", 200)
    rec = core.tm.InMemoryTelemetryRecorder
    project, *_ = core._frontend(str(root.resolve()), core._Telemetry(rec(), rec()), cfg.pointer, cfg.ai)
    return project


def shape(row, model, exits, truth, view):
    records = records_for({"types": row[view]}) if row[view] else []
    index = sia._index_records(records)
    report, missed, dead = one(model, records, index, exits, truth)
    return dict(counts=report, missed=missed, dead=dead, digest=digest(row[view]))


def result(table, case, gold, edges):
    rec = asdict(dyn.score_callgraph_predictions(case, edges, table=table))
    norm = normalized(table, edges)
    selected = {k: rec[k] for k in GRAPH}
    assert (len(norm & gold), len(norm - gold), len(gold - norm)) == tuple(
        rec["whole_" + k] for k in ("tp", "fp", "fn")
    )
    return dict(**selected, digest=digest(sorted(edges)), extra=sorted(norm - gold),
                missing=sorted(gold - norm))


def workload(row):
    budget = row["local_budget"] or {}
    timing = dict(wall_s=row["solver_s"], cpu_ns=row["cpu_ns"],
                  scheduled=budget.get("scheduled", 0), visits=budget.get("visited", 0),
                  deferred=budget.get("deferred", 0), exhausted=int(row["exhausted"]))
    info = row["domain"]
    paired = {k: row[k + "_sha256"] for k in ("roles", "selection", "queries", "source")}
    paired.update(incoming=info["incoming"], support=info["support"], before=digest(info["before"]))
    return dict(
        timing=timing, pair=paired, **info["final"], applied=info["inserted"],
        attempts=info["attempts"], placed=row["stats"].get("accepted source atoms", 0),
        offered=len(row.get("queries", [])), writes=sum(row["dispatch"]["owned"].values()),
        uses=len(row["dispatch"]["supported"]), proof_calls=row["dispatch"]["supported"],
        links_unpublished=row["dispatch"]["omitted"],
        selected=sum(len(x[1]) for x in row.get("selection", [])),
        changed_visits=sum(row["advisor"].get(q, 0) for q in row["changed"]),
    )


def state(case, row, full, graphs, evidence, model, exits, table, gold):
    truth = case.sidecar_ground_truth
    seen = {v for _, v in pairs(case.exact_call_edges)}
    executed = {v for e in pairs(case.exact_call_edges) for v in e}
    decoys = {v for _, v in pairs(case.decoy_edges)} - executed
    supported = normalized(table, pairs([e for e in row["edges"] if e[3] == "Exact"]))
    scores = {k: result(table, case, gold, val) for k, val in graphs.items()}
    assert supported <= normalized(table, graphs["native"])
    check = summarise(dict(row, reach=full), executed, decoys)
    if full != row["reach"]:
        check["original"] = summarise(row, executed, decoys)
    unclassified = set(check["after"]["unclassified"])
    check["non_functions"] = sorted(unclassified & (table.modules | table.classes))
    check["outside_functions"] = sorted(unclassified - set(check["non_functions"]))
    return dict(
        views=scores, type_audit=shape(row, model, exits, truth, "types"),
        old=shape(row, model, exits, truth, "legacy"), reach=check,
        executed_callees=len(seen), exact_hits=len(gold & supported),
        exact_misses=sorted(gold - supported), exact_exports=len(supported),
        work=workload(row), changes=evidence,
    )


def evaluate(case, folder=MICRO, variants=MAIN):
    uid = case.case_id
    runs = read(folder, uid, variants)
    special = (DEST / "L" / (uid + ".json")).exists()
    if special:
        alt = read(DEST, uid, ("L",))["L"]
        for k in ("roles_sha256", "queries_sha256", "source_sha256"):
            assert alt[k] == runs["L"][k]
        runs["signature"] = alt
    with dyn.isolated_case_workspace(case) as root:
        query = EntryQuery(root, runs["B"])
        projections = {a: (reach_table(root, r), *query.apply(r)) for a, r in runs.items()}
        model = frontend(root)
        exits = exit_sites(model)
        table = dyn.build_case_symbol_table(root)
    gold = normalized(table, case.exact_call_edges)
    results = {a: state(case, r, *projections[a], model, exits, table, gold)
               for a, r in runs.items()}
    proof = query.proof
    verification = query.record()
    if proof:
        active = {s for pair in pairs(case.exact_call_edges) for s in pair}
        verification.update(
            negative=len(set(proof.functions) - set(proof.scopes)),
            silenced=sorted((set(proof.functions) - set(proof.scopes)) & active),
            scalar_checked=proof.result_digest is not None,
            wrong_scalar=proof.result_digest is not None and proof.result_digest != scalar_digest(case.expected_return),
        )
    return dict(uid=uid, category=case.category, tier=case.tier,
                closed=case.is_closed_world, reference=len(gold), recheck=verification, arms=results)


def choose(row, arm):
    if arm == "signature" and arm not in row["arms"]:
        return row["arms"]["L"]
    return row["arms"][arm]


def add_counts(counts, r):
    for key in ("exact_hits", "exact_exports"):
        counts[key] += r[key]
    for key in ("type_audit", "old"):
        counts.update({key + "_" + k: x for k, x in r[key]["counts"].items()})
    for mode in ("before", "after", "current"):
        stage = r["reach"]["current"] if mode == "current" else mode
        counts.update({mode + "_" + k: x for k, x in r["reach"][stage].items() if type(x) is int})
    counts.update(r["work"]["timing"])
    counts.update({k: v for k, v in r["work"].items() if type(v) is int})


def summary(cases, arm):
    counts = Counter()
    views = {v: Counter() for v in VIEWS}
    for item in cases:
        r = choose(item, arm)
        for k, v in r["views"].items():
            views[k].update({a: v[a] for a in GRAPH})
            views[k]["whole_perfect"] += int(not (v["whole_fp"] or v["whole_fn"]))
        add_counts(counts, r)
    return dict(counts=counts, views=views)


def verify_state(a, r, case):
    assert set(r["views"]) == set(VIEWS)
    work = r["work"]
    t = work["timing"]
    assert t["scheduled"] == t["visits"] + t["deferred"] <= 200
    assert 0 <= work["applied"] <= work["attempts"] <= 200
    assert r["reach"]["current"] == ("before" if a in ("C0", "CL") else "after")
    for step in ("before", "after"):
        rec = r["reach"][step]
        assert rec["false_silences"] == len(rec["failures"])
        assert rec["checked"] + len(rec["unclassified"]) == rec["observed"]
    for k, v in r["views"].items():
        assert v["whole_tp"] + v["whole_fn"] == case["reference"]
        assert v["whole_fn"] == len(v["missing"]) and v["whole_fp"] == len(v["extra"])
    assert r["views"]["native"]["whole_tp"] >= r["exact_hits"]
    assert r["exact_hits"] + len(r["exact_misses"]) == case["reference"]
    assert set(map(tuple, r["views"]["native"]["missing"])) <= set(map(tuple, r["exact_misses"]))


def verify(rows):
    assert len(rows) == len({x["uid"] for x in rows}) == 160
    assert sum("signature" in x["arms"] for x in rows) == 14
    for case in rows:
        arms = case["arms"]
        assert set(MAIN) <= arms.keys() <= set(ARM)
        assert len({r["work"]["pair"]["source"] for r in arms.values()}) == 1
        for a, b in (("P0", "C0"), ("L", "CL")):
            p, q = (case["arms"][i]["work"] for i in (a, b))
            assert p["pair"] == q["pair"] and p["applied"] == q["applied"]
            assert not (q["heuristic"] or q["unresolved"] or q["speculative"])
        for a, r in arms.items():
            verify_state(a, r, case)
    display(rows)


def display(rows):
    for arm in ARM:
        s = summary(rows, arm)
        v, stats = s["views"], s["counts"]
        print(arm, " | ".join("/".join(str(v[k][m]) for m in ("whole_tp", "whole_fp", "whole_fn"))
                             for k in VIEWS), "exact", stats["exact_hits"], "type exit silence",
              stats["type_audit_violations"], stats["type_audit_dead_exits"],
              stats["current_false_silences"], "retained", stats["current_retained_decoys"])


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    if sys.argv[1:] == ["--record"]:
        results = [evaluate(case) for case in dyn.discover_pydysem_cases()]
        verify(results)
        write(RESULT, results)
    else:
        verify(json.loads(RESULT.read_text()))


if __name__ == "__main__":
    main()
