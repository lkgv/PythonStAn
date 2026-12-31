"""Counterfactual call choices within one method under two frozen backgrounds."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from itertools import product
from pathlib import Path

from scripts.v31.anchor_trial import score, signature
from scripts.v31.isolate_decisions import key
from scripts.v31.isolate_trial import execute
from scripts.v31.isolated_source import verify
from scripts.v31.library_trial import tables
from scripts.v31.matched_eval import _verified_publication
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.property_candidates import propose
from scripts.v31.replay_receiver import receipts
from scripts.v31.supplement_grid import blends, groups

SCOPE = "furl.furl.furl.asdict"
METHODS = ("furl.furl.Path.asdict", "furl.furl.Query.asdict", "furl.furl.Fragment.asdict")


def positions(table, plan):
    parts = groups(41, table, plan)
    rows = sorted((r for r in table["offers"] if r["scope"] == SCOPE), key=lambda x: x["column"])
    assert len(rows) == len({r["column"] for r in rows}) == 3
    assert all(r["line"] == 1433 and r["protected"] and r["static"] == SCOPE for r in rows)
    assert tuple(r["model"] for r in rows) == METHODS
    blocks = [[r["key"]] for r in rows]
    assert blocks[:2] == parts[2:]
    fresh = {r["key"] for r in plan["items"] if r["fresh"]}
    assert not fresh.intersection(blocks[-1])
    return blocks


def schedule(table, plan):
    assert table["uid"] == 41 and table["source"] == plan["source"]
    parts = positions(table, plan)
    jobs = []
    for arm, bit in (("S2", "0"), ("O2", "1")):
        for bits in product("01", repeat=3):
            mask = "".join(bits)
            changed = blends(table, arm, parts, mask)
            prior = bit * 2 + mask[:2] if mask[2] == bit else None
            if prior is not None:
                assert changed == blends(table, arm, groups(41, table, plan), prior)
            jobs.append(dict(arm=arm, mask=mask, prior=prior, identity=key(changed, arm)))
    assert len({r["identity"] for r in jobs}) == 16
    return dict(conditions=fingerprint(table), parts=parts, jobs=jobs)


def trial(source, outdir, scoring, arm, table):
    target = outdir / "scored" / f"{arm}.json"
    hidden = outdir / "unscored" / target.name
    getter = outdir / "candidate" / target.name
    if any(x.exists() for x in (target, hidden, getter)):
        raise FileExistsError(target)
    raw, out = execute(source, table, arm)
    raw["published"] = signature(raw)
    raw["library"] = tables(out, raw)
    raw["unscored_hash"] = fingerprint(raw)
    write(hidden, raw)
    publication = out.pt_solver.settled_publication()
    assert publication is not None
    rows = [asdict(r) for r in propose(out)]
    _verified_publication(out, raw)
    assert publication is out.pt_solver.settled_publication()
    rec = dict(
        uid=41,
        arm=arm,
        name=arm + "." + outdir.name,
        signature=signature(raw),
        treatment=raw["treatment"],
        emissions=receipts(raw),
        projections=rows,
    )
    assert rec["signature"] == raw["published"]
    write(getter, dict(rec, seal=fingerprint(rec)))
    score(raw, out, scoring)
    write(target, raw)
    print(arm, outdir.name, len(rows), raw["published"][:16], flush=True)


def run(base, scoring):
    source = base / "isolated" / "41" / "source"
    _, proof = verify(source, 41)
    settings = base / "complete" / "treatments" / "41" / "conditions.json"
    table = json.loads(settings.read_text())["choices"]
    plan = json.loads((PUB / "complete_schedule.json").read_text())["projects"]["41"]
    assert table["source"] == proof["source"]
    design = schedule(table, plan)
    path = base / "cube" / "schedule.json"
    if path.exists() and json.loads(path.read_text()) != design:
        raise ValueError("Different switch plan")
    write(path, design)
    for job in design["jobs"]:
        if job["prior"] is None:
            arm, mask = job["arm"], job["mask"]
            changed = blends(table, arm, design["parts"], mask)
            assert job["identity"] == key(changed, arm)
            trial(source, path.parent / mask, scoring, arm, changed)


if __name__ == "__main__":
    if not __debug__ or os.getenv("PYTHONHASHSEED") != "0" or len(sys.argv) != 3:
        raise SystemExit("Use hash seed zero, trial directory and scoring checkout")
    run(*map(Path, sys.argv[1:]))
