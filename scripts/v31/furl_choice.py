"""Swap one recorded source proposal in each direction. Never consult a trace."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import matched
from scripts.v31.native import canonical, graph_rows, solve, write
from scripts.v31.native_report import fingerprint
from scripts.v31.receiver_trials import evidence
from scripts.v31.replay_receiver import DECISIONS, build, receipts

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    classify_three_valued_reachability,
    discover_unified_entry_roots,
)
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed

UID = 41
CHOICE = "b82fb7ceada81d"
SITE = 5321
HOST = "furl.furl.furl.remove"
CHILD = "furl.furl.Fragment.remove"
SUPPORTED = ("S2", "O2", "AS2", "AO2")


def decide(offers, by_key, arm):
    assert arm in ("S2", "O2")
    choices = []
    seen = set()
    for row in offers:
        key = row["key"]
        assert key not in seen
        seen.add(key)
        if key == CHOICE:
            assert row["static"] == HOST and row["model"] == CHILD and not row["protected"]
        use_model = (arm == "O2") ^ (key == CHOICE)
        selected = row["model" if use_model else "static"]
        if selected:
            choices.append((by_key[key], selected, row["protected"]))
    assert CHOICE in seen
    return choices


def alternate(uid, root, arm, rule):
    assert uid == UID and rule == "coarse"
    original = build(uid, root, arm, rule)
    lens = Lens(root, legacy_locations=True)
    index = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    inputs = json.loads(DECISIONS.read_text())[str(uid)]
    assert inputs["source"] == lens.digest and len(index) == len(lens.calls)
    decisions = decide(inputs["offers"], index, arm)
    q = index[CHOICE]
    assert q.host.name == HOST and q.node.lineno == 1402 and q.node.col_offset == 12
    candidate = LinkedSeed(lens, decisions, binding=rule)
    assert candidate.lookup.keys() == original.lookup.keys()
    delta = {k for k in original.lookup if original.lookup[k] != candidate.lookup[k]}
    assert len(delta) == 1 and delta <= original.method_sites and delta <= candidate.method_sites
    assert original.method_sites == candidate.method_sites
    return candidate


def global_only(root, arm, plan):
    with patch.object(matched, "build", alternate):
        cfg, _, injector, rule = matched.adapters(UID, root, arm, plan)
    cfg = replace(
        cfg,
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )
    raw, out, _, _ = solve(root, arm, (injector, None, None), cfg)
    raw.update(
        uid=UID,
        arm=arm,
        receiver=evidence(out, injector, rule),
        accepted=injector.decisions,
        seeds=dict(injector.stats),
        local_budget=None,
    )
    return raw, out


def full(root, arm, plan):
    with patch.object(matched, "build", alternate):
        raw, out = matched.calculate(UID, root, arm, plan)
    matched.check(raw)
    assert raw["local_budget"]["deferred"] == 0
    return raw, out


def verdicts(out, raw):
    edges = CallGraphClient().extract_call_graph(out, current=True)
    assert fingerprint(graph_rows(edges)) == fingerprint(raw["edges"])
    roots = discover_unified_entry_roots(out)
    _, states = classify_three_valued_reachability(out, edges, roots, frozenset())
    return {canonical(q): v.name for q, v in states.items()}


def run(root, dest, mode, arm):
    if mode not in ("local", "global") or arm not in SUPPORTED:
        raise ValueError("Choose a known arm and scope")
    if mode == "global" and arm not in ("S2", "O2"):
        raise ValueError("Role exchange only applies to local trials")
    target = dest / mode / f"{arm}.json"
    if target.exists():
        raise FileExistsError(target)
    plan = matched.prepare(UID, root)
    execute = full if mode == "local" else global_only
    raw, out = execute(root, arm, plan)
    assert raw["settled"] and not raw["exhausted"]
    raw["verdicts"] = verdicts(out, raw)
    raw["intervention"] = dict(ticket=CHOICE, arm=arm, stage=mode)
    write(target, raw)
    print(
        mode,
        arm,
        len(raw["accepted"]),
        len(raw["edges"]),
        fingerprint(receipts(raw))[:18],
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 5:
        raise SystemExit(
            "Set hash seed 0. Provide the masked project folder, new output directory, scope and arm"
        )
    run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4])
