"""Measure source and native outcomes of a guard change on fully solved states."""

from __future__ import annotations

import json
from collections import Counter

from scripts.v31.anchor_trial import GLOBAL, LOCAL, signature
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import diff, study
from scripts.v31.line_contrasts import ANCHORS, EXTRA, observations
from scripts.v31.matched import LIMIT, check
from scripts.v31.native import DEV, NAMES, canonical, is_test, truth_for
from scripts.v31.native_report import PUB, exact, fingerprint, load, relative, valid
from scripts.v31.replay_receiver import DECISIONS, receipts


def cases(mode):
    if mode not in ("global", "local"):
        raise ValueError("Unknown trial")
    return GLOBAL if mode == "global" else LOCAL


def verify_seal(raw, unscored):
    assert set(raw.keys() - unscored.keys()) == {"inclusion", "r10", "closed_failures"}
    assert not (unscored.keys() & {"inclusion", "r10", "closed_failures", "metrics"})
    assert all(raw[k] == v for k, v in unscored.items())
    expected = fingerprint({k: v for k, v in unscored.items() if k != "unscored_hash"})
    assert unscored["unscored_hash"] == expected
    assert raw["published"] == signature(raw) == signature(unscored)


def publication(directory, mode, arm, uid):
    base = load("matched" if mode == "local" else "method_coarse_0", arm, uid)
    name = f"{mode}/{arm}/{uid}.json"
    raw = json.loads((directory / name).read_text())
    unscored = json.loads((directory / "unscored" / name).read_text())
    assert unscored["published"] == raw["published"] == signature(raw) == signature(unscored)
    assert all(raw[key] == val for key, val in unscored.items())
    assert "r10" not in unscored and "inclusion" not in unscored
    assert raw["uid"] == uid and raw["arm"] == arm and raw["mode"] == mode
    assert raw["settled"] and not raw["exhausted"]
    if mode == "local":
        check(raw)
        assert base["design"] == raw["design"]
    return base, raw


def proof_inputs(uid):
    anchor = uid in (23, 41, 46)
    events = json.loads((ANCHORS if anchor else EXTRA).read_text())[str(uid)]["events"]
    rows = json.loads((PUB / "selector_receipts.json").read_text())
    facts = {}
    for r in rows:
        if r["uid"] == uid and r["scheduled"] and r["protected"]:
            key = r["key"]
            line, _, pairs = observations(r, events[key], anchor)
            facts[key] = (r, line, pairs)
    return facts


def site(row, item, choices, proof):
    meta, observed, truth = proof
    target = meta[choices]
    stmt = item["stmt"]
    installed = [r for r in row["receiver"]["items"] if r["stmt"] == stmt]
    assert len(installed) <= 1
    assert item["offered"] == bool(target)
    if installed:
        record = installed[0]
        assert item["reason"] == "open" and target == record["callee"]
        assert (record["scope"], record["line"]) == (meta["scope"], meta["line"])
        assert not record["anchor_closed"] and record["ports"] > 0
        status = record["action"]
        labels = record["raw"]
    else:
        status = "none"
        labels = []
    publication = any(
        (canonical(a), canonical(b), n) == (meta["scope"], target, meta["line"])
        for a, b, n, _ in row["edges"]
    )
    return dict(
        target=target,
        matched=target in truth,
        line=target in observed,
        installed=bool(installed),
        action=status,
        tags=labels,
        exported=publication,
    )


def summarize_guard(row, proofs, inputs):
    intervention = row["intervention"]
    assert row["offers"] == fingerprint(inputs)
    events = intervention["items"]
    assert events.keys() == proofs.keys()
    selection = "model" if row["arm"].endswith("O2") else "static"
    results = {k: site(row, z, selection, proofs[k]) for k, z in events.items()}
    return dict(pre=intervention, post=results, offers=row["offers"])


def protected_closed_records(data, view):
    return Counter(
        fingerprint(r) for r in data if not r[-1] and r[3] and (view == "All" or not is_test(r[0]))
    )


def released(data, view):
    return {fingerprint(e) for e in data if e[3] == "Exact" and valid(view, e[:2])}


def losses(x, y):
    return dict(lost=(x - y).total(), gained=(y - x).total())


def record_changes(before, after, view):
    a, b = (protected_closed_records(d["types"], view) for d in (before, after))
    x, y = (Counter(released(d["edges"], view)) for d in (before, after))
    return dict(closed=losses(a, b), exact_rows=losses(x, y))


def safeguards(raw):
    reach = raw["r10"]["after"]
    inc = raw["inclusion"]
    return dict(
        checked=reach["checked"],
        negatives=reach["negatives"],
        false_silences=len(reach["false_silences"]),
        exit_checked=inc["normal_exit_checked_funcs"],
        exit_flags=inc["normal_exit_dead_violations"],
        closed_sites=inc["certified_closed_sites"],
        closed_errors=inc["certified_closed_violations"],
    )


def seeds(raw):
    return {fingerprint(r) for r in raw["accepted"] if r[5] and r[6:] == []}


def sources(raw):
    return {fingerprint(r) for r in raw["accepted"] if r[5] and r[6:] == ["source"]}


def admissions(pair):
    before, after = pair
    a, b = sources(before), sources(after)
    left, right = seeds(before), seeds(after)
    counts = [sum(k[5] for k in z["accepted"]) for z in pair]
    assert counts == [len(a) + len(left), len(b) + len(right)] and max(counts) <= LIMIT
    return dict(
        accepted=counts,
        applied=[z["activation"]["open_seed_accepted"] for z in pair],
        fallback=dict(before=len(left), after=len(right), unchanged=len(left & right)),
        source=dict(before=len(a), after=len(b), unchanged=len(a & b)),
    )


def record_pair(blob, obs):
    x, y = blob
    effect = study(x, y, obs)
    for v in VIEWS:
        assert effect[v]["exact"] == relative(exact(y, v), exact(x, v), obs)
    return dict(
        emissions=[receipts(z) for z in blob],
        changes=effect,
        checks=[safeguards(z) for z in blob],
        budget=[z["local_budget"] for z in blob],
        **admissions(blob),
        shifts={v: record_changes(x, y, v) for v in VIEWS},
        hashes={k: diff(x, y, k) for k in ("types", "raw", "edges")},
        timing=[z["solver_s"] for z in blob],
        proof=y["published"],
    )


def analysis(blob, obs, proofs, inputs):
    x, y = blob
    guard = summarize_guard(y, proofs, inputs)
    record = record_pair(blob, obs)
    assert record["source"]["unchanged"] == record["source"]["before"]
    return dict(**record, evidence=guard)


def gather(directory, mode):
    decisions = json.loads(DECISIONS.read_text())
    data = {}
    for uid in DEV:
        trials = {a: publication(directory, mode, a, uid) for a in cases(mode)}
        observed, _ = truth_for(uid)
        facts = proof_inputs(uid)
        pairs = [("S2", "O2")] if mode == "global" else [("S2", "O2"), ("AS2", "AO2")]
        arms = {k: analysis(r, observed, facts, decisions[str(uid)]) for k, r in trials.items()}
        contrasts = {
            o: [study(x, y, observed) for x, y in zip(trials[s], trials[o], strict=True)]
            for s, o in pairs
        }
        data[str(uid)] = dict(project=NAMES[uid], arms=arms, contrasts=contrasts)
        print(NAMES[uid], mode, "guard and selector contrasts", flush=True)
    return data
