"""Reconstruct 160 entry projections and itemize the residual errors in the full graph."""

from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import asdict

from scripts.v31.check_public import ROOT, ledger
from scripts.v31.extended_trials import ARMS, audit, certify
from scripts.v31.finite_trials import summarize
from scripts.v31.native import dyn
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import graphs, read
from scripts.v31.trial_tables import store

from pythonstan.clients_and_eval.entry_events_v31 import _split
from pythonstan.tcb_core.gates.finite_properties_v31 import prove_descriptors

STEM = "descriptor_entry"


def normalized(table, edges):
    return {x for u, v in edges if (x := dyn.normalize_case_edge(table, u, v)) and x[0] != x[1]}


def classify(table, case, graph):
    score = asdict(dyn.score_callgraph_predictions(case, graph, table=table))
    gold = normalized(table, [*case.target_dynamic_edges, *case.auxiliary_edges])
    actual = normalized(table, graph)
    assert score["whole_tp"] == len(actual & gold)
    assert score["whole_fn"] == len(gold - actual)
    assert score["whole_fp"] == len(actual - gold)
    return dict(
        score=score,
        digest=fingerprint(sorted(graph)),
        missing=sorted(gold - actual),
        extra=sorted(actual - gold),
    )


def retry(case):
    with dyn.isolated_case_workspace(case) as source:
        assert not (source / "ground_truth.json").exists()
        assert not (source / "_spec.json").exists()
        return prove_descriptors(source, case.entry_module, case.entry_func)


def check_prior(proof, reason, record):
    assert record["refusal"] == reason
    assert fingerprint(record["proof"]) == fingerprint(asdict(proof) if proof else None)


def result_for(table, case, arm, previous, record, original, update):
    prior = _split(previous, original).calls
    prior_state = classify(table, case, prior)
    earlier = record["arms"][arm + "_typed"]
    assert prior_state["digest"] == earlier["digest"]
    assert fingerprint(prior_state["score"]) == fingerprint(earlier["score"])
    out = _split(prior, update).calls
    result = classify(table, case, out)
    result.update(
        prior=prior_state["digest"],
        gained=sorted(set(prior_state["missing"]) - set(result["missing"])),
        lost=sorted(set(result["missing"]) - set(prior_state["missing"])),
        removed_extra=sorted(set(prior_state["extra"]) - set(result["extra"])),
        new_extra=sorted(set(result["extra"]) - set(prior_state["extra"])),
    )
    if not update:
        assert prior_state["digest"] == result["digest"]
    return result


def inspect(case, record, shared):
    original, why = certify(case)
    check_prior(original, why, record)
    graphs_by_arm = graphs(case, *shared)
    proof, reason = retry(case) if not original else (None, None)
    update = proof.invocation if proof else None
    assert (original, proof).count(None) >= 1
    evidence = audit(case, update) if proof else {}
    table = dyn.build_case_symbol_table(case.case_dir)
    arms = {a: result_for(table, case, a, graphs_by_arm[a], record, original, update) for a in ARMS}
    return dict(
        certified_earlier=bool(original),
        refusal=reason,
        proof=asdict(proof) if proof else None,
        audit=evidence,
        arms=arms,
    )


def run_trials():
    earlier = read("extended_entry")
    baseline = json.loads((ROOT / "artifacts/v3/static_controls.json").read_text())
    shared = (
        baseline["details"]["H"],
        read("dynamic_dispatch"),
        read("entry_dispatch"),
        read("anchors"),
        read("finite_4096")["results"],
        ledger(),
    )
    data = {}
    audit_counts = Counter()
    for case in dyn.discover_pydysem_cases():
        name = case.case_id
        assert name not in data
        data[name] = inspect(case, earlier["results"][name], shared)
        audit_counts.update(data[name]["audit"])
    assert len(data) == 160 and data.keys() == earlier["results"].keys()
    return dict(results=data, anchor=fingerprint(earlier), additional_checks=dict(audit_counts))


def compare(results):
    scores = []
    for arm in ARMS:
        rows = [r["arms"][arm] for r in results.values()]
        scores.append(
            dict(
                arm=arm,
                **summarize([r["score"] for r in rows]),
                **{
                    tag: sum(len(r[tag]) for r in rows)
                    for tag in ("gained", "lost", "removed_extra", "new_extra")
                },
            )
        )
    return scores


def residuals(results):
    for name, row in sorted(results.items()):
        for arm in ARMS:
            for label in ("gained", "lost", "removed_extra", "new_extra", "missing", "extra"):
                for caller, callee in row["arms"][arm][label]:
                    yield dict(case=name, arm=arm, kind=label, caller=caller, callee=callee)


def run(record=False):
    data = run_trials()
    scores = compare(data["results"])
    if record:
        store(STEM, data)
    saved = json.loads((PUB / f"{STEM}.json").read_text())
    assert fingerprint(saved) == fingerprint(data)
    verify_file(PUB / f"{STEM}.csv", scores, record)
    verify_file(PUB / f"{STEM}_residuals.csv", list(residuals(data["results"])), record)
    print("Additional complete entry proofs", data["additional_checks"])
    for row in scores:
        print(
            row["arm"],
            "target",
            row["f1"],
            "whole",
            row["whole_f1"],
            "gained",
            row["gained"],
            "lost",
            row["lost"],
        )
    for field in ("missed", "extra", "silences", "scalar_mismatch"):
        assert data["additional_checks"][field] == 0
    assert all(row["lost"] == 0 for row in scores)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions and use no arguments or record")
    run(bool(sys.argv[1:]))
