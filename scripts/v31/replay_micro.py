"""Rebuild the static transfer and dynamic admission decisions from public evidence only."""

import json
from collections import defaultdict
from dataclasses import asdict
from hashlib import sha256

from scripts.v31.check_public import ART, ROOT, ledger
from scripts.v31.dispatch_trials import request
from scripts.v31.entry_trials import job
from scripts.v31.finite_trials import project, summarize
from scripts.v31.native import dyn, pairs
from scripts.v31.provider import MODEL, canonical

from pythonstan.frontend.config_cues_v31 import cues
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.finite_v31 import prove
from pythonstan.untrusted_llm.dispatch_v31 import Dynamics, tokens
from pythonstan.untrusted_llm.entry_prompt_v31 import closure, structure


def read(name):
    return json.loads((ART / (name + ".json")).read_text())


def check_receipt(item, request, engine, p, approved):
    rid = sha256((MODEL + canonical(request)).encode()).hexdigest()
    assert approved[rid] == request["label"] and rid == item["request"]
    ids = {v: k for k, v in tokens(p.choices).items()}
    payload = canonical(dict(picks=[ids[q] for q in item["picks"]]))
    picked, why = engine.choose(p, payload)
    assert picked == tuple(item["picks"]) and why == item["reason"]


def validate(engine, p, items, entry, approved):
    independent = dict(
        H=p.static(), wide=p.choices, configured=p.named[:3], structure=structure(engine, p)
    )
    for arm, options in independent.items():
        chosen, why = engine.validate(p, options)
        assert chosen == tuple(items[arm]["picks"]) and why == items[arm]["reason"]
    for arm, want in [("model", True), ("no_data", False)]:
        check_receipt(items[arm], request(engine, p, want), engine, p, approved)
    for arm, think in [("plain", False), ("deliberate", True)]:
        check_receipt(items[arm], job(engine, p, entry, think), engine, p, approved)


def trial(engine, a, b, entry, approved):
    offers = engine.opportunities()
    extra = defaultdict(set)
    for p, r, s in zip(offers, a, b, strict=True):
        assert p.site.site == r["site"] == s["site"]
        assert list(p.choices) == r["choices"] == s["choices"]
        allarms = {**r["decisions"], **s["decisions"]}
        validate(engine, p, allarms, entry, approved)
        for arm, item in allarms.items():
            extra[arm].update((p.site.host.name, q) for q in item["picks"])
    return extra


def graphs(case, control, first, second, anchors, proofs, approved):
    entry = case.entry_module + "." + case.entry_func
    raw = control[case.case_id]["edges"]
    base = pairs(raw)
    with dyn.isolated_case_workspace(case) as root:
        cert, why = prove(root, case.entry_module, case.entry_func)
        record = proofs[case.case_id]
        assert why == record["refusal"]
        assert canonical(asdict(cert) if cert else None) == canonical(record["proof"])
        finite = project(base, cert)
        extra = defaultdict(set)
        if not cert:
            engine = Dynamics(
                Lens(root, non_test=False), cues(root.iterdir()), raw, anchors[case.case_id]
            )
            a = first["receipts"][case.case_id]["rows"]
            b = second["receipts"].get(case.case_id, [])
            extra = trial(engine, a, b, entry, approved)
    result = {arm: finite | extra[arm] for ref in (first, second) for arm in ref["summary"]}
    result["native"] = base
    result["connected"] = closure(finite, entry, extra["structure"])
    for mode in ("plain", "deliberate"):
        result[mode + "_connected"] = closure(finite, entry, extra[mode])
    return result


def verify():
    if not __debug__:
        raise RuntimeError("Do not disable assertions")
    first, second = read("dynamic_dispatch"), read("entry_dispatch")
    approved = ledger()
    control = json.loads((ROOT / "artifacts/v3/static_controls.json").read_text())["details"]["H"]
    anchors = read("anchors")
    proofs = read("finite_4096")["results"]
    scores = defaultdict(list)
    for case in dyn.discover_pydysem_cases():
        variants = graphs(case, control, first, second, anchors, proofs, approved)
        table = dyn.build_case_symbol_table(case.case_dir)
        for arm, edges in variants.items():
            actual = asdict(dyn.score_callgraph_predictions(case, edges, table=table))
            ref = first if arm in first["summary"] else second
            assert canonical(actual) == canonical(ref["details"][case.case_id][arm]), (
                case.case_id,
                arm,
            )
            scores[arm].append(actual)
    for arm, rows in scores.items():
        assert len(rows) == 160
        reference = first if arm in first["summary"] else second
        aggregate = summarize(rows)
        assert aggregate == reference["summary"][arm]["overall"]
        print(
            arm,
            "TP",
            aggregate["tp"],
            "FP",
            aggregate["fp"],
            "FN",
            aggregate["fn"],
            "F1",
            aggregate["f1"],
        )
    print("Replayed", len(scores), "treatments across 160 cases")


if __name__ == "__main__":
    verify()
