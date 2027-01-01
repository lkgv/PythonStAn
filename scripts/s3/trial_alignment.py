"""Post-hoc links from all measured expression targets to pair scoring IDs.

Build on the signed nine-project references only. Each opaque ID is salted
by the original property request. The mapping contains no source text or
project identifiers beyond the already released numeric IDs.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import sys

from scripts.s3 import claim_evidence as ev, demand_headroom as ceiling, feedback_plan, live_outcomes
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_extract import identities
from scripts.v31.s3_tables import UIDS, read, receipt


SIGNED = "b571fe33c2a7d5d229ed676adb4e657218c263a473c852c9e0db49b7b38d28c6"
FILE = PUB / "scale3_expression_pairs.json"


def gather(base, folder):
    specs = ev.inputs()
    blocks = []
    for item in read(ev.EVIDENCE):
        uid, mode = item["uid"], item["mode"]
        assert uid in UIDS and mode in ("full","library")
        ref = ev.reference(base, uid, mode, {}, folder)
        ids = identities(ref["trace"]["both"])
        seen = defaultdict(set)
        for *position, target in ev.filtered(uid, "Production", ref["expression"]):
            seen[tuple(position)].add(target)
        assignments = {}
        rows = ev.proposals(base, uid, specs[uid])
        assert set(rows) == set(item["rows"])
        for key, (pos, _, _) in rows.items():
            choices = {ev.opaque(key, [q])[0]:ids[pos[0],q] for q in sorted(seen[pos])}
            assert sorted(choices) == item["rows"][key]["seen"]
            if choices:
                assignments[key] = choices
        blocks.append(dict(uid=uid, mode=mode, labels=digest(sorted(ids)), links=assignments))
        print(uid,mode,len(assignments),sum(map(len,assignments.values())),flush=True)
    return blocks


def verify(data):
    assert digest(data) == SIGNED
    origin = read(ceiling.FILE)
    assert digest({int(k):v for k,v in origin["links"].items()}) == ceiling.LINKS
    out = {(r["uid"],r["mode"]):r for r in data}
    assert len(out) == len(data) == 18
    summaries = read(ev.EVIDENCE)
    assert origin["nominations"] == digest(summaries)
    sizes = {}
    for r in summaries:
        uid, mode = r["uid"],r["mode"]
        actual = out[uid,mode]
        assert actual["labels"] == origin["project_labels"][str(uid)]
        # Library and production use the complete ordinal order with a
        # filtered denominator. IDs need not fit inside that smaller count.
        assert actual["links"] == out[uid,"full"]["links"]
        if uid not in sizes:
            full = read(receipt(uid,"full"))["arms"][0]
            assert full["label_order"] == actual["labels"]
            sizes[uid] = full["views"]["All"]["values"]["labels"]
        size = sizes[uid]
        links = actual["links"]
        assert set(links) == {k for k,v in r["rows"].items() if v["seen"]}
        prev = []
        for key, values in links.items():
            expected = r["rows"][key]
            assert sorted(values) == expected["seen"]
            assert len(set(values.values())) == len(values)
            assert all(type(i) is int and 0 <= i < size for i in values.values())
            prev.extend([key,values[v]] for v in set(expected["members"]) & set(values))
        if mode == "full":
            assert sorted(prev) == origin["links"][str(uid)]
    return out


def selections():
    rows = live_outcomes.records()
    tasks = read(feedback_plan.SYNTAX)["rows"]
    result = {}
    for r,t in zip(rows,tasks,strict=True):
        assert r["key"] == t["parent"]
        r["picks"]["Available"] = list(r["menu"])
        r["picks"]["Observed"] = sorted(r["seen"])
        original = t["original"]
        assert original not in result
        result[original] = r
    return result


def run(base=None, folder=None):
    if base:
        content = gather(base, folder)
        verify(content)
        use(FILE,content)
    data = read(FILE)
    verify(data)
    print("All expression targets", digest(data))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or args and (args[0] != "--build" or len(args) != 3):
        raise ValueError("Use [--build STAGING TYPES]")
    run(*map(Path,args[1:]))
