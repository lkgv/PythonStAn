"""Estimate direct recovery headroom after deduplicating witness pairs.

This is an oracle diagnostic, independent of solving. The complete set of
observed expression targets bounds direct recovery without additional losses.
This does not predict any indirect effect, verification success or timing.
"""
from __future__ import annotations

from itertools import chain
import sys

from scripts.s3 import claim_evidence as ev, demand_headroom, trial_alignment as mapping
from scripts.v31.s3_tables import emit, read, receipt

METHODS = ("Observed", "Available", "Menu1", "Bind1", "Bind4", "S3", "First", "Dialogue")
STAGES = ("all", "top1")


def voted(row, method, stage):
    names = row["picks"][method]
    if stage == "top1":
        assert method not in ("Observed","Available","S3","Bind4")
        return names[:1]
    assert stage == "all"
    return names


def project(uid, info, candidates, labels, control, method, stage):
    assert labels["labels"] == control["label_order"]
    truth = control["views"]["Production"]
    baseline = truth["hits"]
    known = set(truth["sites"]["known"])
    offers, matched, spans = 0, 0, 0
    pairs, named, physical = set(), set(), set()
    for key, spec in info["rows"].items():
        entry = candidates[key]
        assert entry["uid"] == uid and entry["seen"] == set(spec["seen"])
        names = voted(entry,method,stage)
        offers += len(names)
        hits = set(names) & entry["seen"]
        if not hits:
            continue
        spans += 1
        matched += len(hits)
        for value in hits:
            pair = uid, labels["links"][key][value]
            pairs.add(pair)
            if spec["sites"]:
                physical.add(pair)
            if known.intersection(spec["sites"]):
                named.add(pair)
    counts = dict(names=offers, matched_expressions=spans, matched_targets=matched)
    groups = dict(distinct=pairs)
    for k in ("exported","joint"):
        difference = pairs - {(uid,i) for i in baseline[k]}
        prefix = "missing_" + ("export" if k == "exported" else "joint")
        groups.update({prefix:difference,prefix+"_with_site":difference & physical,prefix+"_known":difference & named})
    assert groups["missing_export"] <= groups["missing_joint"]
    return counts, groups


def selections():
    links = mapping.verify(read(mapping.FILE))
    records = mapping.selections()
    sheets = {(r["uid"],r["mode"]):r for r in read(ev.EVIDENCE)}
    return links, records, sheets


def evaluate(controls,mode,data):
    links, records, sheets = data
    cache = {}
    for u, row in controls.items():
        for method in METHODS:
            stages = STAGES[:1] if method in ("Observed","Available","S3","Bind4") else STAGES
            for stage in stages:
                cache[u,method,stage] = project(u,sheets[u,mode],records,links[u,mode],row,method,stage)
    return cache


def rollup(cache, tag, mode):
    out, compared = [], []
    for panel, uids in demand_headroom.PANELS:
        stats = {}
        for method, stage in dict.fromkeys(k[1:] for k in cache):
            group = [cache[u,method,stage] for u in uids]
            counts = {k:sum(r[k] for r, _ in group) for k in group[0][0]}
            unique = {k:set(chain.from_iterable(s[k] for _,s in group)) for k in group[0][1]}
            stats[method,stage] = unique
            out.append(dict(study=tag, mode=mode, panel=panel, method=method, scope=stage, **counts,
                            **{k:len(v) for k,v in unique.items()}))
        for prev in ("S3","First","Bind1","Bind4","Available"):
            for stage in (STAGES if prev in ("First","Bind1") else STAGES[:1]):
                record = dict(study=tag,mode=mode,panel=panel,before=prev,after="Dialogue",scope=stage)
                for key in ("distinct","missing_export","missing_joint"):
                    a, b = stats[prev,stage][key], stats["Dialogue",stage][key]
                    for label, diff in (("gains",b-a),("losses",a-b),("kept",a & b)):
                        record[key+"_"+label] = len(diff)
                    record[key+"_net"] = len(b)-len(a)
                compared.append(record)
    return out, compared


def run(save=False):
    data = selections()
    rows, shifts = [], []
    for mode in ("full","library"):
        controls = {uid:next(r for r in read(receipt(uid,mode))["arms"]
                             if r["k"] == 200 and r["label"] == "-V") for uid in mapping.UIDS}
        a, b = rollup(evaluate(controls,mode,data),"s2r",mode)
        rows.extend(a)
        shifts.extend(b)
    check = [r for r in rows if (r["mode"],r["panel"],r["scope"]) == ("full","All9","all")]
    assert len(check) == len(METHODS)
    for item in check:
        print(*(item[k] for k in ("method","names","matched_expressions","matched_targets","distinct",
                                 "missing_export","missing_export_known","missing_joint")))
    prior, = [r for r in check if r["method"] == "S3"]
    assert prior["missing_export"] == 91 and prior["missing_joint"] == 184
    emit("live_opportunities",rows,save)
    emit("live_opportunity_changes",shifts,save)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([],["--build"]):
        raise ValueError("Use [--build]")
    run("--build" in sys.argv)
