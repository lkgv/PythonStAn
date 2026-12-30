"""Replay global-only method binding from pinned public projects and label-free decisions.

The WTForms single-change diagnostic is a post-hoc explanation on development data.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from hashlib import sha256

from scripts.v3.arms import configuration
from scripts.v31.native import ART, DEV, NAMES, mask, solve, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.receiver_trials import evidence

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed

SWAP = "364f2f141f4349"
DECISIONS = PUB / "method_choices.json"


def prepare():
    records = {}
    for uid in DEV:
        source = ART / f"stage2/tickets/{uid}.json"
        lock = json.loads(source.read_text())
        offer = json.loads(source.with_suffix(".decisions.json").read_text())
        table = {
            x["key"]: {k: x[k] for k in ("key", "static", "model", "protected")}
            for x in offer
            if x["scheduled"]
        }
        records[str(uid)] = dict(
            source=lock["source"], offers=[table[x] for x in lock["scheduled"]]
        )
    if DECISIONS.exists() and json.loads(DECISIONS.read_text()) != records:
        raise ValueError("decision drift")
    write(DECISIONS, records)


def build(uid, root, arm, rule, *, swap=False):
    lens = Lens(root, legacy_locations=True)
    inputs = json.loads(DECISIONS.read_text())[str(uid)]
    if inputs["source"] != lens.digest or arm not in ("O2", "S2"):
        raise ValueError("wrong snapshot or arm")
    by_key = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    assert len(by_key) == len(lens.calls)
    if swap and (uid != 28 or sum(x["key"] == SWAP for x in inputs["offers"]) != 1):
        raise ValueError("wrong swap")
    decisions = []
    for row in inputs["offers"]:
        model = (arm == "O2") ^ (swap and row["key"] == SWAP)
        choice = row["model" if model else "static"]
        if choice:
            decisions.append((by_key[row["key"]], choice, row["protected"]))
    return LinkedSeed(lens, decisions, binding=rule)


def derive(uid, arm, rule, swap=False):
    root = mask(uid)
    cfg = replace(
        configuration("H", 200),
        enable_local_refine=False,
        enable_smt=False,
        enable_backfill=False,
        max_refinement_queries=0,
    )
    injector = build(uid, root, arm, rule, swap=swap)
    raw, out, _, _ = solve(root, arm, (injector, None, None), cfg)
    raw["receiver"] = evidence(out, injector, rule)
    raw["accepted"] = injector.decisions
    return raw


def receipts(x):
    return {k: fingerprint(x[k]) for k in ("edges", "types", "accepted", "raw", "receiver")}


def run(uid, arm, rule, swap):
    name = arm + ("_swap" if swap else "")
    raw = derive(uid, arm, rule, swap)
    path = PUB / "method_replay.json"
    key = f"{uid}.{name}.{rule}"
    if path.is_file():
        expected = json.loads(path.read_text()).get(key)
        if expected and receipts(raw) != expected:
            raise ValueError("native graph or evidence differs " + key)
    write(ART / f"stage3/source_replay/{uid}/{name}-{rule}.json", raw)
    print(NAMES[uid], key, "graph", fingerprint(raw["edges"]), flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python with assertions enabled")
    if sys.argv[1:] == ["prepare"]:
        prepare()
    else:
        for value in sys.argv[1:] or ["28.O2.coarse"]:
            n, label, mechanism = value.split(".")
            if label not in ("S2", "O2", "S2_swap", "O2_swap"):
                raise ValueError("unknown selector")
            run(int(n), label.removesuffix("_swap"), mechanism, label.endswith("_swap"))
