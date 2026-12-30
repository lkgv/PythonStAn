"""Requery the locked sites with complete entry evidence. No private trace enters the prompt."""

import hashlib
import json
import re
import sys

from scripts.v31.dispatch_trials import scoped, score, summarize
from scripts.v31.native import ART, dyn, write
from scripts.v31.provider import PRIVATE, canonical
from scripts.v31.score_open import responses

from pythonstan.untrusted_llm.entry_prompt_v31 import closure, prompt, structure

ARMS = ("structure", "connected", "plain", "deliberate", "plain_connected", "deliberate_connected")


def job(engine, ticket, entry, thinking):
    messages = prompt(engine, ticket, entry)
    user = messages[-1]["content"]
    if re.search(
        r"(?i)(decoy|ground.truth|expected_return|d[1-8]_\d\d|is_closed_world|triggers)", user
    ):
        raise ValueError("Residual label marker")
    prefix = "reason" if thinking else "plain"
    digest = hashlib.sha256(canonical(messages).encode()).hexdigest()
    return dict(
        label=f"entry.{prefix}.{digest[:25]}",
        messages=messages,
        thinking=thinking,
        max_tokens=4096 if thinking else 190,
    )


def lock():
    original = json.loads((ART / "stage3/micro/dispatch_lock.json").read_text())
    wanted = {r["case"] for r in original}
    return original, [c for c in dyn.discover_pydysem_cases() if c.case_id in wanted]


def prepare():
    original, cases = lock()
    lookup = {(r["case"], r["site"]): r for r in original}
    jobs = []
    marks = []
    for c in cases:
        _, _, _, engine = scoped(c)
        entry = c.entry_module + "." + c.entry_func
        for p in engine.opportunities():
            row = lookup.pop((c.case_id, p.site.site))
            if row["choices"] != list(p.choices):
                raise ValueError("changed options")
            jobs.extend(job(engine, p, entry, v) for v in (False, True))
            marks.append(
                dict(
                    case=c.case_id,
                    site=p.site.site,
                    structural=structure(engine, p),
                    job=jobs[-1]["label"],
                )
            )
    if lookup or len({j["label"] for j in jobs}) != len(jobs):
        raise ValueError("bad tickets")
    f = PRIVATE / "entry.json"
    if f.exists() and json.loads(f.read_text()) != jobs:
        raise ValueError("changed prompts")
    write(f, jobs)
    write(ART / "stage3/micro/entry_lock.json", marks)
    print(len(cases), len(marks), len(jobs), max(len(canonical(x)) for x in jobs))


def decide(engine, p, entry, answers):
    s, why = engine.validate(p, structure(engine, p))
    selected = dict(structure=dict(picks=s, reason=why))
    for name, thinking in (("plain", False), ("deliberate", True)):
        j = job(engine, p, entry, thinking)
        locked, receipt = answers.pop(j["label"])
        if locked != j:
            raise ValueError("changed query")
        if receipt["status"] == "ok":
            picks, state = engine.choose(p, receipt["content"])
        else:
            picks, state = (), receipt["status"]
        selected[name] = dict(picks=picks, reason=state, request=receipt["request_sha256"])
    return selected


def graphs_for(c, answers):
    _, _, base, engine = scoped(c)
    entry = c.entry_module + "." + c.entry_func
    rows = []
    proposed = {arm: set() for arm in ("structure", "plain", "deliberate")}
    for p in engine.opportunities():
        decisions = decide(engine, p, entry, answers)
        for arm, row in decisions.items():
            proposed[arm].update((p.site.host.name, q) for q in row["picks"])
        rows.append(
            dict(site=p.site.site, choices=p.choices, scope=p.site.host.name, decisions=decisions)
        )
    graphs = {}
    for arm, added in proposed.items():
        graphs[arm] = base | added
        graphs["connected" if arm == "structure" else arm + "_connected"] = closure(
            base, entry, added
        )
    assert all(base <= g for g in graphs.values())
    return graphs, rows


def evaluate():
    answers = responses("entry")
    original, cases = lock()
    changed = {c.case_id for c in cases}
    control = json.loads((ART / "public/finite_4096.json").read_text())["results"]
    scores = {k: {a: r["score"] for a in ARMS} for k, r in control.items() if k not in changed}
    receipts = {}
    for c in cases:
        graphs, rows = graphs_for(c, answers)
        receipts[c.case_id] = rows
        scores[c.case_id] = {arm: score(c, g) for arm, g in graphs.items()}
    assert len(scores) == 160 and not answers
    return write_report(scores, receipts)


def write_report(scores, receipts):
    summary = {}
    for arm in ARMS:
        overall = summarize([s[arm] for s in scores.values()])
        groups = {
            k: summarize([s[arm] for case, s in scores.items() if case.startswith(k)])
            for k in sorted({k[:2] for k in scores})
        }
        summary[arm] = dict(overall=overall, groups=groups)
        print(arm, overall, "D8", groups["d8"]["f1"])
    write(
        ART / "public/entry_dispatch.json", dict(summary=summary, details=scores, receipts=receipts)
    )


if __name__ == "__main__":
    if sys.argv[1] == "prepare":
        prepare()
    elif sys.argv[1] == "score":
        evaluate()
    else:
        raise ValueError("use prepare or score")
