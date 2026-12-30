"""Compare identical deterministic transfers above the locked static and model proposals."""

from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import asdict

from scripts.v31.check_public import ART, ROOT, ledger
from scripts.v31.finite_trials import project, summarize
from scripts.v31.native import dyn, pairs, write
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_micro import graphs, read

from pythonstan.clients_and_eval.entry_events_v31 import _split
from pythonstan.tcb_core.gates.finite_extended_v31 import prove_extended, scalar_digest

ARMS = ("native", "connected", "deliberate", "deliberate_connected", "plain_connected")
DEST = ART / "extended_entry.json"


def certify(case):
    with dyn.isolated_case_workspace(case) as root:
        assert not (root / "ground_truth.json").exists() and not (root / "_spec.json").exists()
        proof, reason = prove_extended(root, case.entry_module, case.entry_func)
    return proof, reason


def audit(case, cert):
    observed = pairs(case.exact_call_edges)
    executed = {node for edge in observed for node in edge}
    negatives = set(cert.functions) - set(cert.scopes)
    graph = pairs(cert.calls)
    assert all(not t.get("args") and not t.get("env") for t in case.feasible_triggers)
    return {
        "proved": 1,
        "files_read": len(cert.data_digests),
        "call_pairs": len(graph),
        "missed": len(observed - graph),
        "extra": len(graph - observed),
        "negative": len(negatives),
        "silences": len(negatives & executed),
        "scalar_checked": int(cert.result_digest is not None),
        "scalar_mismatch": int(
            cert.result_digest is not None
            and scalar_digest(case.expected_return) != cert.result_digest
        ),
    }


def _score(case, outputs, previous):
    table = dyn.build_case_symbol_table(case.case_dir)
    observed = pairs(case.exact_call_edges)
    records = {}
    for k, v in outputs.items():
        score = asdict(dyn.score_callgraph_predictions(case, v, table=table))
        records[k] = dict(
            score=score,
            digest=fingerprint(sorted(v)),
            additions=sorted(v - previous[k]),
            removals=sorted(previous[k] - v),
            lost=sorted((previous[k] - v) & observed),
        )
    return records


def study():
    first, second = read("dynamic_dispatch"), read("entry_dispatch")
    control = json.loads((ROOT / "artifacts/v3/static_controls.json").read_text())["details"]["H"]
    shared = (control, first, second, read("anchors"), read("finite_4096")["results"], ledger())
    evidence = {}
    safety = Counter()
    for case in dyn.discover_pydysem_cases():
        cert, why = certify(case)
        previous = graphs(case, *shared)
        results = {k: project(previous[k], cert) for k in ARMS}
        for arm in ARMS:
            parts = _split(previous[arm], cert)
            key = arm + "_typed"
            previous[key] = previous[arm]
            results[key] = parts.calls
            allocations = pairs(parts.allocations)
            assert results[key] <= results[arm] <= results[key] | allocations
        if cert:
            safety.update(audit(case, cert))
        evidence[case.case_id] = dict(
            proof=asdict(cert) if cert else None,
            refusal=why,
            first_proof=bool(shared[4][case.case_id]["proof"]),
            arms=_score(case, results, previous),
        )
    return report(evidence, safety)


def report(evidence, safety):
    assert len(evidence) == 160
    assert all(not v["first_proof"] or v["proof"] for v in evidence.values())
    for check in ("silences", "missed", "extra", "scalar_mismatch"):
        assert safety[check] == 0, (check, safety[check])
    assert not any(r["lost"] for v in evidence.values() for r in v["arms"].values())
    print("proofs and invocation checks", dict(safety))
    seen = {k[:2] for k in evidence}
    totals = {}
    for arm in (*ARMS, *(k + "_typed" for k in ARMS)):
        grouped = {
            code: summarize(
                [v["arms"][arm]["score"] for k, v in evidence.items() if k.startswith(code)]
            )
            for code in sorted(seen | {""})
        }
        combined = grouped.pop("")
        totals[arm] = dict(overall=combined, breakdown=grouped)
        print(arm, combined)
    return dict(safety=safety, results=evidence, summary=totals)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Extended entry trial requires assertions")
    outcome = study()
    if DEST.exists():
        assert fingerprint(outcome) == fingerprint(json.loads(DEST.read_text()))
        print("160 extended certificates or explicit refusals replayed")
    elif sys.argv[1:] == ["record"]:
        write(DEST, outcome)
    else:
        raise ValueError("Missing extended entry evidence")
