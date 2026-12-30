"""Compare projected Furl endpoints with the actual 32 analyzer publications."""

from __future__ import annotations

import json

from scripts.v31.furl_bridge import ARMS
from scripts.v31.furl_choice import CHILD, HOST, UID
from scripts.v31.furl_effect import publications, safety
from scripts.v31.furl_grid import without
from scripts.v31.furl_subset import EXISTING, ROUTES, confirmed, connection, patterns
from scripts.v31.indirect import VIEWS, adjacency, evaluate, levels, single_view
from scripts.v31.native import pairs, truth_for
from scripts.v31.native_report import fingerprint, relative
from scripts.v31.replay_receiver import receipts

FACTORS = ("fragment", "path", "query", "target")


def project(edges, observed, code):
    mask = code[:3]
    use = code[-1]
    assert mask in patterns() and use in ("0", "1") and len(code) == 4
    links = [connection(kind) for kind, *_ in ROUTES] + [(HOST, CHILD)]
    eligible = set(links)
    assert eligible <= observed
    included = {e for flag, e in zip(code, links, strict=True) if flag == "1"}
    fixed = (edges & observed) - eligible
    return fixed | included


def endpoints(graph, observed):
    assert graph <= observed
    excluded = adjacency(observed)[HOST]
    return levels(adjacency(graph), HOST, excluded)[5]


def comparison(before, after):
    return dict(
        old=len(before),
        new=len(after),
        gained=len(after - before),
        lost=len(before - after),
        first=fingerprint(sorted(before)),
        last=fingerprint(sorted(after)),
    )


def select(directory, arm, mask, model, baseline):
    reverse = model ^ (arm == "O2")
    active = baseline[int(reverse)]
    if mask == "111":
        return active
    if mask == "011":
        return without(directory / "no-bridge", "global", arm, reverse, active)
    path = directory / "subsets" / arm / f"{mask}-{int(model)}.json"
    trial = json.loads(path.read_text())
    assert trial["setting"] == dict(arm=arm, model=model, mask=mask)
    assert trial["accepted"] == active["accepted"]
    assert trial["settled"] and not trial["exhausted"] and trial["local_budget"] is None
    assert trial["uid"] == UID and trial["arm"] == arm
    return trial


def outcomes(raw, view, observed):
    truth, graphs = single_view({"H": raw}, view, observed)
    data = evaluate(truth, graphs)["H", 5]
    edges, exact = graphs["H"]
    return dict(
        hits=len(edges & truth),
        exports=len(edges),
        exact_hits=len(exact & truth),
        five=data["supported"],
        five_exact=data["exact_supported"],
        unsupported=data["unsupported"],
        endpoints=len(endpoints(edges & truth, truth)),
    )


def effect(baseline, current, observed, code):
    truth, graphs = single_view({"H": baseline, "candidate": current}, "Production", observed)
    before = project(graphs["H"][0], truth, code)
    after = graphs["candidate"][0] & truth
    x, y = endpoints(before, truth), endpoints(after, truth)
    return dict(
        projection=comparison(x, y),
        matched=comparison(before, after),
        whole_delta=relative(pairs(current["edges"]), pairs(baseline["edges"]), observed),
        direct=(HOST, CHILD) in after,
        bindings=[connection(kind) in after for kind, *_ in ROUTES],
    )


def measurement(raw, original, arm, code, observed):
    confirmed(raw, code[:3])
    checks = safety(raw["verdicts"], observed) if "verdicts" in raw else raw["r10"]["after"]
    return dict(
        arm=arm,
        code=code,
        prior_design=code[:3] in EXISTING,
        receipts=receipts(raw),
        safety=checks,
        **effect(original, raw, observed, code),
        outcomes={v: outcomes(raw, v, observed) for v in VIEWS},
    )


def gather(directory):
    observed, _ = truth_for(UID)
    rows = []
    for arm in ARMS:
        baseline = publications(directory / "reversal", "global", arm)
        for mask in patterns():
            for digit in "01":
                raw = select(directory, arm, mask, digit == "1", baseline)
                row = measurement(raw, baseline[0], arm, mask + digit, observed)
                rows.append(row)
    return rows
