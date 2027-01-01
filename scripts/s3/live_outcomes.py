"""Post-hoc, expression-level scoring of committed property suggestions.

Inputs are public one-way commitments. Nothing in this module produces a
request or a solver input. A match is a witness, never an exclusive type proof.
"""
from __future__ import annotations

from collections import Counter
from math import ceil
import sys

from scripts.s3 import claim_evidence, feedback_ledger, feedback_plan, live_ledger
from scripts.v31.s3_tables import DEV, PANEL, UIDS, emit, read

ALL = (("All", UIDS), ("Scale3", PANEL), ("Dev6", DEV), *((str(i), (i,)) for i in UIDS))
DECIDED = ("request", "abstain", "refuted")
SELECTORS = ("S3", "Menu1", "Bind1", "Bind4", "First", "Dialogue")


def expressions():
    proofs = read(claim_evidence.EVIDENCE)
    rows = {}
    # The passing-phase expression witnesses are identical in these two
    # views. The set of reached solver statements can differ between builds.
    for uid in UIDS:
        left, right = (next(r["rows"] for r in proofs if r["uid"] == uid and r["mode"] == m)
                       for m in ("full", "library"))
        assert left.keys() == right.keys()
        for k, e in left.items():
            assert k not in rows
            assert all(e[f] == right[k][f] for f in ("seen", "members", "span"))
            rows[k] = (uid, e)
    return rows


def records(complete=True):
    refs = expressions()
    signed = read(feedback_plan.SYNTAX)["rows"]
    initial = read(live_ledger.CHOICES)["rows"]
    calls = feedback_ledger.public_cost(live_ledger.COST)
    extra, paired = {}, {}
    if complete:
        votes = read(feedback_ledger.CHOICES)
        extra = {r["parent"]:r for r in votes["rows"]}
        paired = {(r["parent"], r["variant"]):r for r in votes["diagnostics"]}
        calls += feedback_ledger.public_cost(feedback_ledger.COST)
        assert len(extra) == len(signed)
    index = {r["request"]:r for r in calls if r["uid"] != "0"}
    assert len(index) + 1 == len(calls)
    data = []
    for plan, first in zip(signed, initial, strict=True):
        key, parent = plan["original"], plan["parent"]
        uid, e = refs.pop(key)
        assert parent == first["request"] and uid == plan["uid"]
        menu = plan["menu"]
        assert menu and len(set(menu)) == len(menu)
        def take(positions):
            return [menu[i] for i in positions]
        rank = take(plan["rank"])
        first_cost = index.pop(parent)
        trials = {"First": (first_cost, first["reason"])}
        picks = dict(S3=e["members"], Menu1=menu[:1], Bind1=rank[:1],
                     Bind4=rank[:4], First=take(first["ordinals"]))
        if complete:
            other = extra.pop(parent)
            picks["Dialogue"] = take(other["ordinals"])
            if len(menu) > 1:
                trials["Dialogue"] = (index.pop(other["request"]), other["reason"])
            else:
                assert other["request"] is None and picks["First"] == picks["Dialogue"]
            if first_cost["status"] == "truncated":
                for variant in ("long", "compact"):
                    v = paired.pop((parent, variant))
                    trials[variant] = (index.pop(v["request"]), v["reason"])
                    picks[variant] = take(v["ordinals"])
        assert all(int(r["uid"]) == uid and (reason == "request") == bool(picks[k])
                   for k, (r, reason) in trials.items())
        data.append(dict(uid=uid, menu=menu, rank=rank, seen=set(e["seen"]), picks=picks,
                         key=parent, trials=trials, failed=first_cost["status"] == "truncated"))
    assert len(data) == 1070 and not any((refs, index, paired, extra))
    return data


def part(r, name):
    size = len(r["menu"])
    return {"all":True, "singleton":size == 1, "ambiguous":size > 1,
            "2-4":2 <= size <= 4, "5-9":5 <= size <= 9, "10+":size >= 10,
            "cut":r["failed"], "uncut":not r["failed"]}[name]


def groups(rows):
    for name, keys in ALL:
        available = [r for r in rows if r["uid"] in keys]
        for scope in ("all","singleton","ambiguous","cut","uncut","2-4","5-9","10+"):
            sample = [r for r in available if part(r, scope)]
            if sample:
                yield name, scope, sample


def one(data, method):
    options, rank, truth = data["menu"], data["rank"], data["seen"]
    chosen = data["picks"][method]
    assert len(chosen) == len(set(chosen))
    top = chosen[0] if chosen and method != "S3" else None
    proof = set(chosen) & truth
    eligible = bool(set(options) & truth)
    first = rank[0] if rank else None
    # Wrong means absent from observed support, not a semantic disproof.
    hard = bool(first and set(options[:20]) & truth and first not in truth)
    return dict(sites=1, witnessed=bool(truth), eligible=eligible,
                targets=len(truth), eligible_targets=len(set(options) & truth),
                rank_eligible=bool(set(rank) & truth), menu_total=len(options),
                chosen=bool(chosen), nominations=len(chosen), outside=len(set(chosen)-set(options)),
                unassessed=bool(chosen and not truth), chosen_seen=bool(chosen and truth),
                assessed_nominations=len(chosen) if truth else 0, target_hits=len(proof),
                any_hit=bool(proof), on_menu_hit=bool(proof and eligible),
                any_when_ambiguous=bool(proof and len(options)>1),
                wrong1_in20=hard, wrong1_attempted=bool(hard and chosen),
                wrong1_any=bool(hard and proof), wrong1_first=bool(hard and top in truth),
                top1_hit=top in truth, comparable=bool(first and top),
                agreement=bool(first and first == top), ordered=bool(top), chose_index0=top == options[0],
                first_in_menu=bool(top in truth and eligible), top1_eligible=bool(eligible and top))


def score(rows, method):
    result = Counter()
    for r in rows:
        result.update(one(r, method))
    assert result["any_hit"] <= result["chosen_seen"] <= result["witnessed"]
    assert result["top1_hit"] <= result["any_hit"] and result["agreement"] <= result["comparable"]
    assert result["wrong1_first"] <= result["wrong1_any"] <= result["wrong1_in20"]
    result = {k: int(v) for k, v in result.items()}
    # Cached S3 members are an unordered set. Never treat a hash as its #1.
    if method == "S3":
        for key in ("top1_hit","comparable","agreement","ordered","chose_index0","first_in_menu",
                    "top1_eligible","wrong1_first"):
            result[key] = ""
    return dict(result)


def pairs(rows, before, after):
    c = Counter()
    for r in rows:
        left, right, witness = r["picks"][before], r["picks"][after], r["seen"]
        a, b = set(left) & witness, set(right) & witness
        c.update(dict(sites=1, changed=set(left) != set(right), withdrawn=bool(left and not right),
                      added=bool(right and not left), witnessed=bool(witness), before_hit=bool(a),
                      after_hit=bool(b), both=bool(a and b), gain=bool(b and not a), loss=bool(a and not b),
                      gained_targets=len(b-a), lost_targets=len(a-b)))
    assert c["gain"]-c["loss"] == c["after_hit"]-c["before_hit"]
    return {k: int(v) for k, v in c.items()}


def fraction(values, q):
    return sorted(values)[max(0,ceil(len(values)*q)-1)]


def transport(rows, method):
    items = [r["trials"][method] for r in rows if method in r["trials"]]
    if not items:
        return None
    c = Counter()
    ms, tokens = [], []
    for r, why in items:
        stop, length = r["finish"] == "stop", r["finish"] == "length"
        out, reasoning, size = (int(r[key]) for key in ("output", "reasoning", "chars"))
        assert out >= reasoning >= 0 and (why != "request" or stop)
        c.update(dict(requests=1, stop=stop, length=length, other_finish=not (length or stop),
                      nonempty=size>0, reasoning_only=bool(length and out and out == reasoning and not size),
                      above6144=out>6144, stop_above6144=stop and out>6144,
                      typed=why in DECIDED, abstained=why == "abstain", refuted=why == "refuted",
                      nominated=why == "request", invalid=stop and why not in DECIDED,
                      cut_peak=int(r["peak"]) if length else 0))
        c.update({key:int(r[key]) for key in ("input", "hit", "output","reasoning","chars","estimate","peak")})
        ms.append(int(r["latency"]))
        tokens.append(out)
    for name, seq in (("ms",ms),("out",tokens)):
        for pct in (50, 95, 99, 100):
            c[f"{name}_p{pct}"] = fraction(seq, pct/100)
    assert c["nominated"] <= c["typed"] <= c["stop"] and c["stop"] + c["length"] + c["other_finish"] == len(items)
    return {k: int(v) for k, v in c.items()}


def tables(rows, complete):
    census, shifts, use = [], [], []
    for panel, scope, sample in groups(rows):
        group = dict(panel=panel, scope=scope)
        methods = list(SELECTORS if complete else SELECTORS[:-1])
        comparisons = [("S3","First"), ("Bind1","First"), ("Menu1","First")]
        if complete:
            comparisons += [("S3","Dialogue"), ("First","Dialogue"), ("Bind1","Dialogue"), ("Bind4","Dialogue")]
            if scope == "cut":
                methods += ["long", "compact"]
                comparisons += [("First","long"), ("First","compact"), ("compact","long")]
        for method in methods:
            census.append(dict(**group, method=method, **score(sample,method)))
            info = transport(sample,method)
            if info:
                use.append(dict(**group, method=method, **info))
        for a, b in comparisons:
            shifts.append(dict(**group, before=a, after=b, **pairs(sample,a,b)))
    return census, shifts, use


def run(build=False, complete=True):
    rows = records(complete)
    names = ("choices", "changes", "usage")
    results = tables(rows, complete)
    prefix = "c_live" if not complete else "c_dialogue"
    for name, data in zip(names, results, strict=True):
        emit(f"{prefix}_{name}", data, build)
    for r in results[0]:
        if r["panel"] == "All" and r["scope"] in ("all","cut"):
            print(r["scope"],r["method"],r["sites"],r["witnessed"],r["chosen"],r["top1_hit"],r["any_hit"])


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or args not in ([],["--build"],["--first"],["--first","--build"]):
        raise ValueError("Use [--first] [--build]")
    run("--build" in args,"--first" not in args)
