"""Prepare source-only dynamic cases, then score frozen choices. Reads the isolated native H run."""

import hashlib
import json
import re
import sys
from collections import Counter

from scripts.v31.finite_trials import project, score, summarize
from scripts.v31.native import ART, dyn, pairs, write
from scripts.v31.provider import PRIVATE, canonical
from scripts.v31.score_open import responses

from pythonstan.frontend.config_cues_v31 import cues
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.finite_v31 import prove
from pythonstan.untrusted_llm.dispatch_v31 import Dynamics

PUB = ART / "public"
ARMS = ("native", "finite", "H", "wide", "configured", "model", "no_data")


def scoped(case):
    raw = json.loads((ART / f"stage3/micro/H/{case.case_id}.json").read_text())
    with dyn.isolated_case_workspace(case) as root:
        if (root / "ground_truth.json").exists():
            raise ValueError("bad staging")
        cert, _ = prove(root, case.entry_module, case.entry_func)
        base = pairs(raw["edges"])
        if cert is not None:
            return raw, base, project(base, cert), None
        signals = cues(root.iterdir())
        engine = Dynamics(Lens(root, non_test=False), signals, raw["edges"], raw["anchors"])
        return raw, base, base, engine


def request(engine, ticket, use_cues):
    messages = engine.prompt(ticket, use_cues=use_cues)
    body = messages[-1]["content"]
    if re.search(
        r"(?i)(decoy|ground.truth|expected_return|d[1-8]_\d\d|is_closed_world|triggers)", body
    ):
        raise ValueError("Unmasked clue in " + ticket.site.site)
    digest = hashlib.sha256(canonical(messages).encode()).hexdigest()
    tag = "dyn." + digest[:25]
    return dict(label=tag, messages=messages, thinking=False, max_tokens=190)


def prepare():
    jobs = {}
    table = []
    for case in dyn.discover_pydysem_cases():
        _, _, _, engine = scoped(case)
        if engine is None:
            continue
        for p in engine.opportunities():
            full = request(engine, p, True)
            no_data = request(engine, p, False)
            for r in (full, no_data):
                if r != jobs.setdefault(r["label"], r):
                    raise ValueError("collision")
            table.append(
                dict(
                    case=case.case_id,
                    site=p.site.site,
                    choices=p.choices,
                    static=engine.validate(p, p.static())[0],
                    full=full["label"],
                    no_data=no_data["label"],
                )
            )
    print(
        len(jobs),
        "unique requests",
        len(table),
        "sites",
        len({v["case"] for v in table}),
        "projects",
    )
    print(Counter(v["case"][:2] for v in table))
    dest = PRIVATE / "dyn.json"
    rows = list(jobs.values())
    if dest.exists() and json.loads(dest.read_text()) != rows:
        raise ValueError("Changed input lock")
    write(dest, rows)
    write(ART / "stage3/micro/dispatch_lock.json", table)


def model(engine, p, use_data, answers):
    job = request(engine, p, use_data)
    lock, receipt = answers[job["label"]]
    if lock != job:
        raise ValueError("changed job")
    if receipt["status"] != "ok":
        return (), receipt["status"], receipt["request_sha256"]
    values, why = engine.choose(p, receipt["content"])
    return values, why, receipt["request_sha256"]


def choices(engine, p, answers):
    table = {}
    for arm, options in (("H", p.static()), ("wide", p.choices), ("configured", p.named[:3])):
        values, why = engine.validate(p, options)
        table[arm] = dict(picks=values, reason=why)
    for arm, data in (("model", True), ("no_data", False)):
        values, why, req = model(engine, p, data, answers)
        table[arm] = dict(picks=values, reason=why, request=req)
    return table


def decide(case, answers):
    raw, base, finite, engine = scoped(case)
    graphs = {arm: set(finite) for arm in ARMS}
    graphs["native"] = base
    rows = []
    if engine is not None:
        for p in engine.opportunities():
            table = choices(engine, p, answers)
            for arm, out in table.items():
                graphs[arm].update((p.site.host.name, q) for q in out["picks"])
            rows.append(
                dict(
                    site=p.site.site,
                    host=p.site.host.name,
                    kind=p.site.kind,
                    choices=p.choices,
                    configured=p.named,
                    instantiated=p.used,
                    decisions=table,
                )
            )
    if any(not finite <= g for arm, g in graphs.items() if arm != "native"):
        raise ValueError("Heuristic deletion")
    safety = dict(
        reach=raw["safety"]["after"], inclusion=raw["inclusion"], exhaustion=raw["exhausted"]
    )
    return graphs, rows, safety


def totals(scores):
    by_arm = {}
    for arm in ARMS:
        group = {k: v[arm] for k, v in scores.items()}
        all_scores = summarize(list(group.values()))
        by_arm[arm] = dict(
            overall=all_scores,
            groups={
                g: summarize([r for k, r in group.items() if k.startswith(g)])
                for g in sorted({k[:2] for k in group})
            },
        )
        print(arm, all_scores, "D8", by_arm[arm]["groups"]["d8"])
    return by_arm


def evaluate():
    answers = responses("dyn")
    scores = {}
    certificates = {}
    for c in dyn.discover_pydysem_cases():
        graphs, rows, safety = decide(c, answers)
        scores[c.case_id] = {arm: score(c, e) for arm, e in graphs.items()}
        certificates[c.case_id] = dict(rows=rows, safety=safety)
    summary = totals(scores)
    write(
        PUB / "dynamic_dispatch.json", dict(summary=summary, details=scores, receipts=certificates)
    )


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        prepare()
    elif sys.argv[1] == "score":
        evaluate()
    else:
        raise ValueError("use prepare or score")
