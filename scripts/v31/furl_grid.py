"""Paired source-choice and optional receiver-request effects in Furl."""

from __future__ import annotations

import json
from collections import deque

from scripts.v31.furl_bridge import ARMS, SETTER, STMT, TARGET, TICKET
from scripts.v31.furl_choice import CHILD, HOST, UID
from scripts.v31.furl_effect import accepted_changes, budget, evidence, publications, safety
from scripts.v31.indirect import VIEWS, adjacency, evaluate, levels, single_view
from scripts.v31.intervention import study
from scripts.v31.matched import check
from scripts.v31.native import truth_for
from scripts.v31.native_report import fingerprint
from scripts.v31.profile import metrics
from scripts.v31.replay_receiver import receipts


def witness(graph, source, destination, limit):
    queue = deque([(source, [source])])
    seen = {source}
    while queue:
        caller, path = queue.popleft()
        if caller == destination:
            return path
        if len(path) <= limit:
            for target in sorted(graph.get(caller, ())):
                if target not in seen:
                    queue.append((target, path + [target]))
                    seen.add(target)
    return []


def sensitivity(graph, observed):
    outgoing = adjacency(observed)[HOST]
    matched = graph & observed
    g = adjacency(matched)
    old = levels(g, HOST, outgoing)
    return dict(
        short=len(old[3]),
        long=len(old[5]),
        destinations=fingerprint(sorted(old[5])),
        chain=witness(g, HOST, TARGET, 5),
        direct=(HOST, CHILD) in matched,
        bridge=(SETTER, TARGET) in matched,
        matched_graph=fingerprint(sorted(matched)),
    )


def without(path, mode, arm, reverse, control):
    raw = json.loads((path / mode / f"{arm}-{int(reverse)}.json").read_text())
    assert raw["bridge"] == dict(arm=arm, mode=mode, reverse=reverse, omitted=TICKET, stmt=STMT)
    assert raw["uid"] == UID and raw["arm"] == arm
    assert raw["settled"] and not raw["exhausted"]
    assert raw["accepted"] == control["accepted"]
    if mode == "local":
        check(raw)
        assert raw["design"] == control["design"]
    return raw


def adapter(raw, active):
    (row,) = [x for x in raw["receiver"]["items"] if x["stmt"] == STMT]
    assert row["scope"] == SETTER and row["callee"] == TARGET and row["line"] == 997
    assert row["action"] == ("coarse" if active else "plain")
    return {
        k: row[k] for k in ("action", "raw", "ports", "target_closed", "anchor_closed", "errors")
    }


def details(raw, view, observed):
    truth, graphs = single_view({"H": raw}, view, observed)
    c = evaluate(truth, graphs)
    score = metrics(raw, observed, view == "Production")
    s = sensitivity(graphs["H"][0], truth)
    return {
        **s,
        **{k: score[k] for k in ("hits", "exact_hits", "exports", "typed", "closed_typed")},
        "indirect3": c["H", 3]["supported"],
        "indirect5": c["H", 5]["supported"],
        "indirect5_exact": c["H", 5]["exact_supported"],
    }


def cell(raw, observed, active, model):
    chosen = CHILD if model else HOST
    return dict(
        receipts=receipts(raw),
        budget=budget(raw),
        choice=evidence(raw, chosen),
        adapter=adapter(raw, active),
        safety=safety(raw["verdicts"], observed) if "verdicts" in raw else raw["r10"]["after"],
        metrics={view: details(raw, view, observed) for view in VIEWS},
    )


def gather(directory, mode, arm, observed):
    original, reversed_ = publications(directory / "reversal", mode, arm)
    static, model = (original, reversed_) if arm == "S2" else (reversed_, original)
    assert accepted_changes(static["accepted"], model["accepted"]) == (HOST, CHILD)
    result = {}
    detached = {}
    for active in (False, True):
        for choose_model, raw in enumerate((static, model)):
            reverse = bool(choose_model) ^ (arm == "O2")
            current = raw if active else without(directory / "no-bridge", mode, arm, reverse, raw)
            item = cell(current, observed, active, choose_model)
            if not active:
                detached[choose_model] = current
            else:
                item["binding_effect"] = study(detached[choose_model], current, observed)
            result[f"{int(active)}{choose_model}"] = item
    return result


def grid(directory, mode):
    observed, _ = truth_for(UID)
    assert (SETTER, TARGET) in observed
    return {arm: gather(directory, mode, arm, observed) for arm in ARMS}
