"""Compare a locked source-only ordering with both global-only coarse receiver controls."""

from __future__ import annotations

import json
from collections import Counter

from scripts.v31.indirect import DEPTHS, VIEWS, evaluate, single_view
from scripts.v31.native import DEV, NAMES, truth_for
from scripts.v31.native_report import PUB, fingerprint, load, relative, valid
from scripts.v31.profile import metrics, site_widths
from scripts.v31.replay_receiver import receipts
from scripts.v31.runtime_inclusion import exit_sites, frontend, one, records_for, sia
from scripts.v31.runtime_witness import captures_for, conditions, summary

ARMS = ("S2", "inheritance", "O2")
CONTROL = "method_coarse_0"


def changed_rows(uid, raw, folder, prior):
    captures = captures_for(folder, uid)
    assert list(map(summary, captures)) == prior["captures"]
    project = frontend(uid)
    exits = exit_sites(project)
    records = records_for(raw)
    index = sia._index_records(records)
    for (cond, table), old in zip(
        conditions(uid, captures, set(), {}), prior["counts"], strict=True
    ):
        assert all(cond[k] == old[k] for k in ("phase", "source", "view", "label_sha", "pair_sha"))
        if cond["phase"] == "passed" and cond["source"] == "both":
            counts, bad, dead = one(project, records, index, exits, table)
            yield dict(view=cond["view"], **counts, errors=bad, dead=dead)


def diagnostic(uid, raw, folder, prior, changed):
    if changed:
        return list(changed_rows(uid, raw, folder, prior))
    return []


def states(uid, changed, folder):
    data = {a: load(CONTROL, a, uid) for a in ("S2", "O2")}
    path = folder / "solves" / f"{uid}.json"
    assert path.exists() == changed
    if changed:
        raw = json.loads(path.read_text())
        assert raw["arm"] == "inheritance" and raw["uid"] == uid and raw["preset"] == "S2"
        assert raw["settled"] and not raw["exhausted"] and raw["cpu_ns"] > 0
        data["inheritance"] = raw
    else:
        data["inheritance"] = data["S2"]
    return data


def requests(d):
    assert d["settled"] and not d["exhausted"] and d["receiver"]["rule"] == "coarse"
    counts = d["receiver"]["counts"]
    source = [r for r in d["accepted"] if r[5] and r[6:] == ["source"]]
    assert len(source) == len(d["receiver"]["items"])
    seen = Counter(item["action"] for item in d["receiver"]["items"])
    assert {k: n for k, n in seen.items() if k != "plain"} == counts
    return source, seen


def budget(d, arm, reused):
    source, seen = requests(d)
    return dict(
        arm=arm,
        receipt=receipts(d),
        reuse=reused,
        global_exhausted=int(d["exhausted"]),
        unsettled=int(not d["settled"]),
        requests=len(d["accepted"]),
        accepted=sum(r[5] for r in d["accepted"]),
        source_accepted=len(source),
        coarse=seen["coarse"],
        plain=seen["plain"],
        refused=len(source) - seen["coarse"] - seen["plain"],
        wall_s=None if reused else d["elapsed_s"],
        solver_s=None if reused else d["solver_s"],
        cpu_ns=d["cpu_ns"] if arm == "inheritance" and not reused else None,
    )


def panels(view, records, observed):
    obs, graphs = single_view(records, view, observed)
    # The generic reachability routine uses the key H for its reference arm.
    # Supply S2 as reference, then map that key back to S2 in the returned data.
    keys = {a: "H" if a == "S2" else a for a in ARMS}
    reach = evaluate(obs, {keys[a]: v for a, v in graphs.items()})
    base, certified = graphs["S2"]
    for arm in ARMS:
        raw = records[arm]
        g, exact = graphs[arm]
        stats = metrics(raw, observed, view == "Production")
        sizes = site_widths(raw, lambda e: valid(view, e))
        assert stats["hits"] == len(g & obs) and stats["exact_hits"] == len(exact & obs)
        counts = {k: v for k, v in stats.items() if type(v) is int and not k.startswith("reach")}
        counts.update(width_sum=sum(map(len, sizes.values())), **relative(g, base, obs))
        counts.update(
            exact_add=len(exact - certified),
            exact_drop=len(certified - exact),
            exact_hit_add=len((exact - certified) & obs),
            exact_hit_drop=len((certified - exact) & obs),
        )
        downstream = [dict(hops=h, **reach[keys[arm], h]) for h in DEPTHS]
        yield dict(arm=arm, view=view, direct=counts, downstream=downstream)


def project(uid, choice, folder, caps, prior):
    changed = bool(choice["changes"])
    raw = states(uid, changed, folder)
    obs, _ = truth_for(uid)
    assert uid == prior["uid"] == choice["uid"]
    observed = diagnostic(uid, raw["inheritance"], caps, prior, changed)
    return dict(
        uid=uid,
        choices=fingerprint(choice),
        witness=fingerprint(prior),
        runs=[budget(raw[a], a, a == "inheritance" and not changed) for a in ARMS],
        views=[r for v in VIEWS for r in panels(v, raw, obs)],
        audit=observed,
    )


def record(folder, caps):
    previous = json.loads((PUB / "runtime_witness.json").read_text())
    choices = json.loads((folder / "answers.json").read_text())
    for uid, choice, item in zip(DEV, choices, previous, strict=True):
        out = project(uid, choice, folder, caps, item)
        print(
            NAMES[uid],
            choice["changes"],
            [(r["arm"], r["direct"]["hits"]) for r in out["views"] if r["view"] == "Production"],
            flush=True,
        )
        yield out
