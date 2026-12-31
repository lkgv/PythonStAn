"""Blind property projections and control publications on all six stripped trees."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from itertools import product
from pathlib import Path

from scripts.v31.anchor_trial import signature
from scripts.v31.isolate_trial import execute
from scripts.v31.isolated_source import verify
from scripts.v31.matched_eval import _verified_publication
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.property_candidates import propose
from scripts.v31.replay_receiver import receipts
from scripts.v31.supplement_grid import blends, groups


def design(table, plan):
    yield "H", "H", table
    for arm in ("O2", "S2"):
        if table["uid"] != 41:
            yield arm, arm, table
            continue
        parts = groups(41, table, plan)
        stem = "11" if arm == "O2" else "00"
        for bits in product("01", repeat=2):
            mask = stem + "".join(bits)
            selected = blends(table, arm, parts, mask)
            if mask == stem * 2:
                assert selected == table
            yield arm + "." + mask, arm, selected


def trial(root, uid, name, table, arm):
    raw, out = execute(root, table, arm)
    sealed = out.pt_solver.settled_publication()
    assert sealed is not None
    offers = tuple(asdict(x) for x in propose(out))
    assert len(offers) == len({x["stmt"] for x in offers})
    _verified_publication(out, raw)
    assert sealed is out.pt_solver.settled_publication()
    item = dict(
        uid=uid,
        arm=arm,
        name=name,
        signature=signature(raw),
        treatment=raw["treatment"],
        emissions=receipts(raw),
        projections=offers,
    )
    item["seal"] = fingerprint(item)
    return item


def project(base, uid):
    if uid not in DEV:
        raise ValueError("Unknown project")
    tree = base / "isolated" / str(uid) / "source"
    _, proof = verify(tree, uid)
    specs = base / "complete" / "treatments" / str(uid) / "conditions.json"
    table = json.loads(specs.read_text())["choices"]
    plan = json.loads((PUB / "complete_schedule.json").read_text())["projects"][str(uid)]
    assert proof["source"] == table["source"] == plan["source"]
    assert table["uid"] == uid
    for name, arm, offers in design(table, plan):
        path = base / "properties" / str(uid) / (name + ".json")
        if path.exists():
            data = json.loads(path.read_text())
            seal = data.pop("seal")
            assert seal == fingerprint(data)
        else:
            data = trial(tree, uid, name, offers, arm)
            write(path, data)
        print(uid, name, len(data["projections"]), data["signature"][:12], flush=True)


if __name__ == "__main__":
    if not __debug__ or os.getenv("PYTHONHASHSEED") != "0" or len(sys.argv) < 3:
        raise SystemExit("Hash seed 0, study folder and project IDs required")
    for uid in map(int, sys.argv[2:]):
        project(Path(sys.argv[1]), uid)
