"""Reuse only exact original, unselected-by-label request identities on a stripped graph."""

from __future__ import annotations

import json
from hashlib import sha256

from scripts.v31.isolated_source import schedule, verify
from scripts.v31.native_report import fingerprint
from scripts.v31.provider import MODEL, canonical
from scripts.v31.replay_receiver import DECISIONS

from pythonstan.untrusted_llm.investigate_v31 import Investigator

BASE = ("H", "S2", "O2", "full", "fixed_S2", "fixed_O2")


def batch(folder):
    original = json.loads(DECISIONS.read_text())
    wanted = {
        f"lens.{uid}.{row['key']}.canonical.1" for uid, d in original.items() for row in d["offers"]
    }
    jobs = json.loads((folder / "lens.json").read_text())
    replies = json.loads((folder / "lens.responses.json").read_text())
    table = {}
    for j, r in zip(jobs, replies, strict=True):
        if j["label"] not in wanted:
            continue
        wanted.remove(j["label"])
        digest = sha256((MODEL + canonical(j)).encode()).hexdigest()
        if not r.get("from_real_api") or digest != r["request_sha256"] or digest in table:
            raise ValueError("Invalid original provider reply")
        table[digest] = r
    assert not wanted and len(table) == 366
    return table


def answer(ticket, chooser, receipt):
    if receipt is None:
        return dict(available=False, model=None, reason="not covered")
    if receipt["status"] != "ok":
        return dict(available=True, model=None, reason=receipt["status"])
    name, why = chooser.choose(ticket, receipt["content"])
    return dict(available=True, model=name, reason=why)


def resolve(folder, uid, cache):
    lens, info = verify(folder / "source", uid)
    lock = json.loads((folder / "lock.json").read_text())
    target = json.loads((folder / "target.json").read_text())
    assert lock["uid"] == uid and lock["inventory"] == info
    assert all(fingerprint(target[k]) == v for k, v in lock["graph"].items())
    replan = schedule(uid, lens, target["edges"])
    assert fingerprint(replan) == fingerprint({k: lock[k] for k in ("pool", "offers")})
    solver = Investigator(lens, target["edges"])
    jobs = solver.collect()
    index = {row.ident: row for row in jobs}
    assert len(index) == len(jobs)
    new = []
    for r in lock["offers"]:
        choice = answer(index[r["key"]], solver, cache.get(r["request"]))
        new.append(dict(**r, **choice))
    return dict(uid=uid, source=lens.digest, lock=fingerprint(lock), offers=new)


def options(table, arm):
    if arm not in BASE:
        raise ValueError("Unknown treatment")
    if arm.startswith("fixed_"):
        return json.loads(DECISIONS.read_text())[str(table["uid"])]
    offers = []
    if arm != "H":
        offers = [
            {k: r[k] for k in ("key", "static", "model", "protected")}
            for r in table["offers"]
            if r["available"] or arm == "full"
        ]
    return dict(source=table["source"], offers=offers)


def identity(arm):
    if arm not in BASE:
        raise ValueError("Unknown arm")
    return "S2" if arm == "full" else arm.removeprefix("fixed_")


def key(table, arm):
    return fingerprint([identity(arm), options(table, arm)])
