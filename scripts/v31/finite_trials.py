"""Guarded caller specialization on a locked static control. No provider, runtime or labels in prove()."""

import json
import sys
from collections import Counter
from dataclasses import asdict

from scripts.v31.native import ART, ROOT, dyn, pairs, write

from pythonstan.tcb_core.gates.finite_v31 import prove


def project(edges, cert):
    """Only replace in-project function edges of proved scopes on this single invocation."""
    if cert is None:
        return edges.copy()
    scopes = set(cert.scopes)
    definitions = set(cert.functions)
    kept = {(u, v) for u, v in edges if u not in scopes or v not in definitions}
    return kept | pairs(cert.calls)


def score(case, edges):
    return asdict(dyn.score_callgraph_predictions(case, edges))


def summarize(group):
    total = Counter()
    for row in group:
        total.update({k: row[k] for k in ("tp", "fp", "fn", "whole_tp", "whole_fp", "whole_fn")})
    result = dict(total)
    for prefix in ("", "whole_"):
        tp, fp, fn = (total[prefix + k] for k in ("tp", "fp", "fn"))
        result[prefix + "f1"] = round(200 * tp / (2 * tp + fp + fn), 5) if tp else 0
    return result


def evaluation(case, edges, fuel):
    with dyn.isolated_case_workspace(case) as source:
        assert not (source / "ground_truth.json").exists()
        certificate, why = prove(source, case.entry_module, case.entry_func, fuel=fuel)
        output = project(edges, certificate)
    executed = pairs(case.exact_call_edges)
    false_silences = set()
    provable = set()
    if certificate:
        provable = set(certificate.functions) - set(certificate.scopes)
        false_silences = provable & {v for _, v in executed}
    return dict(
        proof=asdict(certificate) if certificate else None,
        refusal=why,
        added=sorted(output - edges),
        withdrawn=sorted(edges - output),
        lost_observed=sorted((edges - output) & executed),
        discharged=sorted(provable),
        false_silences=sorted(false_silences),
        score=score(case, output),
    )


def tournament(fuel=4096):
    control = json.loads((ROOT / "artifacts/v3/static_controls.json").read_text())["details"]["H"]
    per_case = {}
    for case in dyn.discover_pydysem_cases():
        base = pairs(control[case.case_id]["edges"])
        assert score(case, base)["tp"] == control[case.case_id]["score"]["tp"]
        per_case[case.case_id] = evaluation(case, base, fuel)
    assert len(per_case) == len(control) == 160
    return report_cases(per_case, control, fuel)


def report_cases(per_case, control, fuel):
    counts = Counter(e["refusal"] or "proved" for e in per_case.values())
    overall = summarize([e["score"] for e in per_case.values()])
    breakdown = {
        key: summarize([v["score"] for k, v in per_case.items() if k.startswith(key)])
        for key in sorted({k[:2] for k in control})
    }
    failures = {
        k: (v["lost_observed"], v["false_silences"])
        for k, v in per_case.items()
        if v["lost_observed"] or v["false_silences"]
    }
    result = dict(
        fuel=fuel,
        counts=counts,
        overall=overall,
        breakdown=breakdown,
        failures=failures,
        results=per_case,
    )
    write(ART / f"public/finite_{fuel}.json", result)
    print(fuel, counts["proved"], overall, "D7", breakdown["d7"], failures)
    if failures:
        raise RuntimeError("Check lost observations or negative verdicts")


if __name__ == "__main__":
    for b in list(map(int, sys.argv[1:])) or [4096]:
        tournament(b)
