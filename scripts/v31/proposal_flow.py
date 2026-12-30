"""Connect masked source choices to IR binding attempts, solver edges and exports.

Publish only the status of selected targets. Retain source keys throughout.
An observed caller pair does not imply an observed call at the proposed line.
"""

from __future__ import annotations

import json
from collections import defaultdict

from scripts.v31.line_contrasts import ANCHORS, EXTRA, observations
from scripts.v31.matched import SOURCES
from scripts.v31.native import DEV, canonical, write
from scripts.v31.native_report import PUB, fingerprint, load
from scripts.v31.proposal_spans import RECEIPT
from scripts.v31.receiver_report import verify_actions

GLOBAL = "method"
MATCHED = "matched"


def arms(label):
    assert label in (GLOBAL, MATCHED)
    return ("S2", "O2") if label == GLOBAL else SOURCES


def variant(arm):
    return "model" if arm in ("O2", "AO2") else "static"


def counterpart(arm):
    return {"O2": "S2", "S2": "O2", "AS2": "AO2", "AO2": "AS2"}[arm]


def check_position(ticket, span):
    assert all(ticket[n] == span[n] for n in ("scope", "line", "column"))
    assert span["end_line"] >= span["line"]
    assert len(span["statements"]) == len(set(span["statements"]))


def tickets(path=RECEIPT):
    spans = json.loads(path.read_text())
    anchors = json.loads(ANCHORS.read_text())
    events = anchors | json.loads(EXTRA.read_text())
    table = {u: {} for u in DEV}
    for item in json.loads((PUB / "selector_receipts.json").read_text()):
        if not item["scheduled"]:
            continue
        uid, key = item["uid"], item["key"]
        span = spans[str(uid)].pop(key)
        check_position(item, span)
        event = events[str(uid)]["events"].pop(key)
        hits, _, _ = observations(item, event, str(uid) in anchors)
        assert key not in table[uid]
        table[uid][key] = dict(
            **item, statements=span["statements"], supported=hits, exact_span=event.get("span")
        )
    assert not any(spans.values()) and not any(v["events"] for v in events.values())
    return table


def graph(raw):
    at = defaultdict(set)
    for caller, callee, line, proof in raw["edges"]:
        at[canonical(caller), canonical(callee)].add((line, proof))
    return at


def status(at, ticket, target):
    matches = at.get((ticket["scope"], target), ())
    if not matches:
        return "absent"
    same = [proof for line, proof in matches if line == ticket["line"]]
    if not same:
        return "other_line"
    return "exact" if "Exact" in same else "open"


def treatment(label, uid, arm):
    if label == MATCHED:
        return (
            load(MATCHED, arm, uid),
            load(MATCHED, "H", uid),
            load(MATCHED, counterpart(arm), uid),
        )
    current = load("method_coarse_0", arm, uid)
    baseline = load("method_plain_0", arm, uid)
    assert baseline["accepted"] == current["accepted"]
    return current, baseline, load("method_coarse_0", counterpart(arm), uid)


def extract(group, arm, runs):
    target, base, rival = runs
    views = [graph(r) for r in runs]
    evidence = {}
    for key, t in group.items():
        value = t[variant(arm)]
        if value is not None:
            evidence[key] = [status(g, t, value) for g in views]
    return dict(receiver=target["receiver"], seeds=target["seeds"], projection=evidence)


def item_key(item):
    return item["scope"], item["line"], item["stmt"], item["callee"]


def attempts(group, arm, receiver):
    assert receiver["rule"] == "coarse"
    raw = receiver["items"]
    verify_actions([x for x in raw if x["action"] == "coarse"])
    by_position = defaultdict(list)
    for key, t in group.items():
        for stmt in t["statements"]:
            by_position[t["scope"], t["line"], stmt, t[variant(arm)]].append(key)
    selected = {}
    for item in raw:
        (key,) = by_position[item_key(item)]
        assert key not in selected
        assert not group[key]["protected"]
        assert not item["anchor_closed"] and not item["target_closed"]
        selected[key] = item
    return selected


def validate(group, arm, receipt):
    src = variant(arm)
    choices = {k for k, t in group.items() if t[src] is not None}
    shield = sum(group[k]["protected"] for k in choices)
    mapping = attempts(group, arm, receipt["receiver"])
    seeds = receipt["seeds"]
    assert choices == set(receipt["projection"])
    assert seeds.get("consulted", 0) == len(choices)
    assert seeds.get("source verified", 0) == len(mapping)
    assert seeds.get("excluded closed shield", 0) == shield
    assert shield + len(mapping) + seeds.get("no unique open anchor", 0) == len(choices)
    return mapping


def verify_hash(label, key, row, proof):
    sign = proof[key + ".coarse"] if label == GLOBAL else proof[key]["blind"]
    assert fingerprint(row["receiver"]) == sign["receiver"]
    if label == MATCHED:
        assert fingerprint(row["seeds"]) == sign["seeds"]


def data(label, table, record):
    dst = PUB / (label + "_flow.json")
    name = "method_replay" if label == GLOBAL else "matched_replication"
    proof = json.loads((PUB / (name + ".json")).read_text())
    if record:
        out = {
            f"{uid}.{arm}": extract(table[uid], arm, treatment(label, uid, arm))
            for uid in DEV
            for arm in arms(label)
        }
        write(dst, out)
    saved = json.loads(dst.read_text())
    for uid in DEV:
        for arm in arms(label):
            key = f"{uid}.{arm}"
            row = saved.pop(key)
            verify_hash(label, key, row, proof)
            yield uid, arm, row, validate(table[uid], arm, row)
    assert not saved
