"""Seal, dispatch via the separate provider bridge, then replay micro decisions offline."""

from __future__ import annotations

import json
import sys
from collections import Counter

from pythonstan.untrusted_llm.fixpoint_prompts import PROTOCOL, compact, decode, digest
from scripts.v31.fp_decisions import decide
from scripts.v31.fp_directory import valid_lookup
from scripts.v31.fp_micro import MICRO, source_only
from scripts.v31.fp_micro_surface import HINT, MicroDirectory, mask
from scripts.v31.fp_policy import build
from scripts.v31.fp_prepare import PUB, replies, rid, save, use, validate
from scripts.v31.native import dyn
from scripts.v31.provider import MODEL

BATCH = "fp_micro_main"
SECOND = "fp_micro_lookup"
PANEL = PUB / "micro_requests.json"
VOTES = PUB / "micro_decisions.json"
LOOKUPS = PUB / "micro_lookups.json"


def directory(root, uid, folder):
    source_only(root)
    base = json.loads((folder / "B" / (uid + ".json")).read_text())
    assert base["uid"] == uid and not base["exhausted"]
    return MicroDirectory(root, base)


def units(folder=MICRO):
    for case in dyn.discover_pydysem_cases():
        with dyn.isolated_case_workspace(case) as root:
            d = directory(root, case.case_id, folder)
            assert d.entry == case.entry_module + "." + case.entry_func
            yield case.case_id, d


def freeze():
    projects, jobs = {}, {}
    for uid, d in units():
        spec, batch = d.plan()
        products = list(batch)
        assert not jobs.keys() & batch.keys()
        projects[uid] = spec
        jobs.update(batch)
        assert products == [t["request"] for t in spec["rows"]]
    assert len(projects) == 160
    saved = dict(projects=projects, total=len(jobs), order=digest(compact(list(jobs))),
                 model=MODEL, system=digest(PROTOCOL),
                 budget_nanodollars=sum(validate(j) for j in jobs.values()))
    save(BATCH, list(jobs.values()))
    use(PANEL, saved)
    print("Locked inputs", len(jobs), saved["budget_nanodollars"], flush=True)


def index():
    data = json.loads(PANEL.read_text())
    assert data["model"] == MODEL and data["system"] == digest(PROTOCOL)
    keys = [r["request"] for s in data["projects"].values() for r in s["rows"]]
    assert len(keys) == data["total"] == len(set(keys))
    return data


def inputs():
    plan, raw = index(), replies(BATCH)
    assert plan["order"] == digest(compact(list(raw)))
    return plan, raw


def lookup(d, r, env):
    page = decode(env, ["lookup"])
    if not page or not valid_lookup(page["lookup"]):
        return None
    follow = d.opening(d.open[r["site"]], page["lookup"])
    if HINT.search(follow["messages"][1]["content"]):
        return None
    validate(follow)
    return follow


def follow():
    plan, raw = inputs()
    actions, batch = {}, []
    for uid, d in units():
        for r in plan["projects"][uid]["rows"]:
            key = r["request"]
            if "site" in r and (j := lookup(d, r, raw[key])):
                actions[key] = rid(j)
                batch.append(j)
    if batch:
        save(SECOND, batch)
    use(LOOKUPS, actions)
    print("Requested pages", len(actions), sum(map(validate, batch)))


def vote(d, row, env, second, more):
    key = row["request"]
    assert env["request_sha256"] == key
    note = dict(status=env["status"], sha256=digest(env["content"]))
    if "site" in row:
        if key in second:
            j = lookup(d, row, env)
            assert j and rid(j) == second[key]
            env = more[second[key]]
            note.update(follow=second[key], follow_sha256=digest(env["content"]))
        targets, reason = d.decide(d.open[row["site"]], env)
        return dict(targets=targets, reason=reason, **note)
    obj = decide(d, row, env, {}, {})
    if "task" in row:
        for field in ("sentinel", "formal"):
            if field in obj:
                obj[field] = mask(d.reverse, obj[field])
        if "members" in obj:
            obj["members"] = mask(d.reverse, obj["members"])
    return dict(**obj, **note)


def normalize():
    plan, raw = inputs()
    pages = json.loads(LOOKUPS.read_text())
    more = replies(SECOND) if pages else {}
    assert set(more) == set(pages.values())
    votes = {}
    for uid, d in units():
        spec = plan["projects"][uid]
        assert compact(d.plan()[0]) == compact(spec)
        for row in spec["rows"]:
            key = row["request"]
            votes[key] = vote(d, row, raw[key], pages, more)
    assert set(votes) == set(raw)
    use(VOTES, dict(panel=digest(compact(plan)), lookups=digest(compact(pages)), decisions=votes))


def load():
    obj = json.loads(VOTES.read_text())
    assert obj["panel"] == digest(compact(index()))
    assert obj["lookups"] == digest(compact(json.loads(LOOKUPS.read_text())))
    return obj["decisions"]


def micro_config(root, arm, uid, folder=MICRO):
    d = directory(root, uid, folder)
    spec = index()["projects"][uid]
    assert compact(d.plan()[0]) == compact(spec)
    ballots = {} if arm in ("P0", "C0") else load()
    return build(d, arm, spec["rows"], ballots)


def summary():
    plan, decisions = index(), load()
    totals = Counter()
    rows = [r for p in plan["projects"].values() for r in p["rows"]]
    assert decisions.keys() == {r["request"] for r in rows}
    for row in rows:
        v = decisions[row["request"]]
        totals[row["label"].split(".")[1], v["reason"]] += 1
        if "site" in row:
            totals["targets", len(v["targets"])] += 1
        for role in v.get("votes", {}).values():
            totals["scope", role] += 1
    print("Micro", totals)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use assertions")
    if sys.argv[1:] == ["--schedule"]:
        freeze()
    elif sys.argv[1:] == ["--follow"]:
        follow()
    else:
        if sys.argv[1:] == ["--private"]:
            normalize()
        summary()
