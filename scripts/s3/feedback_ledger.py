"""Close the observed-cost ledger for the pre-registered two-turn experiment."""
from __future__ import annotations

from collections import Counter
import csv
import io
from pathlib import Path
import re
import sqlite3
import sys

from scripts.s3 import feedback_budget as batch, feedback_grammar as grammar, feedback_plan as plan
from scripts.s3 import live_budget as bank, live_ledger as meter
from scripts.v31.fp_domain import digest
from scripts.v31.fp_obligations import Task
from scripts.v31.fp_prepare import use
from scripts.v31.s3_freeze import checksum

read = batch.read
COST = batch.PUB / "scale3_c_review_cost.csv"
CHOICES = batch.PUB / "scale3_c_review_proposals.json"
SUMMARY = batch.PUB / "scale3_c_review_accounting.json"
PRIVATE = bank.HOME / "review_decisions.json"
STATIC = bank.HOME / "static_decisions.json"


def public_cost(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def collect():
    spec = read(batch.PLAN)
    opts = {r["request"]:r for r in spec["diagnostic"]+spec["rows"]}
    opts.update({r["request"]:r for r in read(batch.ORIGINAL)["rows"]})
    opts[bank.signature(bank.SMOKE)] = dict(uid=0, hold=bank.price(bank.SMOKE))
    return opts


def checkpoint(items, args):
    values = meter.crosscheck(items, args)
    assert items[:1071] == public_cost(meter.COST)
    spec = read(batch.PLAN)
    assert len(items) == 1071 + batch.N + len(spec["diagnostic"])
    assert {r["request"] for r in items[1071:]} == {q["request"] for q in spec["diagnostic"]+spec["rows"]}
    return values


def private():
    args = collect()
    con = sqlite3.connect(bank.DB.resolve().as_uri()+"?mode=ro", uri=True)
    try:
        con.row_factory = sqlite3.Row
        data = list(con.execute("SELECT * FROM attempts ORDER BY id"))
        reviews = list(map(list, con.execute("SELECT * FROM reviews ORDER BY threshold")))
    finally:
        con.close()
    items, records = [], {}
    for row in data:
        key = row["req"]
        env = meter.audit_envelope(row, key)
        items.append(meter.line(row, args[key], env))
        records[key] = env
    values = checkpoint(items, args)
    meter.reviewed(reviews, values["peak"])
    f = io.StringIO()
    out = csv.DictWriter(f, list(items[0]), lineterminator="\n")
    out.writeheader()
    out.writerows(items[1071:])
    if COST.is_file():
        assert COST.read_bytes() == f.getvalue().encode()
    else:
        COST.write_bytes(f.getvalue().encode())
    return records, reviews


def diagnostics(base, records):
    menu = {}
    for uid in bank.UIDS:
        items = read(base/f"plans/requests-{uid}.json")["rows"]
        tasks = {r["request"]:Task(**r["task"]) for r in items if r.get("task",{}).get("kind") == "PropertyInvocation"}
        chapter = read(bank.HOME/f"chapter-{uid}.json")
        for q in chapter:
            key = q["info"]["original"]
            assert q["info"]["request"] == bank.signature(q["job"])
            assert digest(q["menu"]) == q["info"]["menu"]
            menu[key] = (tasks[key], q["menu"])
    rows = []
    for case in read(batch.PLAN)["diagnostic"]:
        task, options = menu[case["original"]]
        env = records[case["request"]]
        if env is not None:
            vote = meter.live_votes.interpret(task, env, options)
        else:
            vote = dict(reason="transport", members=[], via=[])
        rows.append(dict(request=case["request"], parent=case["parent"], variant=case["variant"],
                         vote=digest(vote), reason=vote["reason"],
                         ordinals=[options.index(q) for q in vote["members"]]))
    return rows


def check_diagnostics(records, signed, rows):
    assert len(records) == len(signed)
    index = {r["request"]:r for r in rows}
    lookup = {r["parent"]:len(r["menu"]) for r in read(plan.SYNTAX)["rows"]}
    counts = Counter()
    for vote, item in zip(records, signed, strict=True):
        assert all(vote[key] == item[key] for key in ("variant","request","parent"))
        result = index[item["request"]]
        cols, variant = vote["ordinals"], vote["variant"]
        assert re.fullmatch("[0-9a-f]{64}", vote["vote"])
        assert len(cols) == len(set(cols)) <= 4
        assert all(type(c) is int and 0 <= c < lookup[item["parent"]] for c in cols)
        assert bool(cols) == (vote["reason"] == "request")
        assert not cols or result["status"] == "ok"
        if variant == "compact":
            assert not int(result["reasoning"])
        counts[variant+"_attempts"] += 1
        counts[variant+"_stops"] += result["status"] == "ok"
        counts[variant+"_proposals"] += bool(cols)
        counts[variant+"_peak"] += int(result["peak"])
    return dict(counts)


def decide(base):
    bank.baseline()
    records, reviews = private()
    manifest = {r["parent"]:r for r in read(batch.PLAN)["rows"]}
    static = {row["parent"]:row for row in read(plan.SYNTAX)["rows"]}
    first = read(meter.PRIVATE)
    assert digest(first) == read(meter.CHOICES)["sealed"]
    votes, cheap, proposals = {}, {}, []
    for uid in bank.UIDS:
        rows = read(base / f"plans/requests-{uid}.json")["rows"]
        old = {r["request"]:Task(**r["task"]) for r in rows if r.get("task",{}).get("kind") == "PropertyInvocation"}
        chapter = read(bank.HOME / f"chapter-{uid}.json")
        group, rank = {}, {}
        for row in chapter:
            key, parent, menu = row["info"]["original"], row["info"]["request"], row["menu"]
            assert key in old and bank.signature(row["job"]) == parent
            meta = static[parent]
            assert meta["original"] == key and digest(menu) == row["info"]["menu"]
            previous = first["groups"][str(uid)][key]
            static_choice = [menu[i] for i in meta["rank"][:1]]
            rank[key] = dict(reason="request" if static_choice else "abstain", members=static_choice, via=[])
            if len(menu) == 1:
                vote = previous
                assert parent not in manifest
                ok, rejected, request = [], [], None
            else:
                request = manifest[parent]["request"]
                if (env := records[request]) is None:
                    vote, ok, rejected = dict(reason="transport", members=[], via=[]), [], []
                else:
                    vote, ok, rejected = grammar.parse(old[key], env, menu, meta["flags"])
            group[key] = vote
            proposals.append(dict(parent=parent, request=request, reason=vote["reason"], vote=digest(vote),
                                  ordinals=[menu.index(x) for x in vote["members"]], routes=ok, rejected=rejected,
                                  static=digest(rank[key])))
        assert set(group) == set(old)
        votes[str(uid)], cheap[str(uid)] = group, rank
    obj = dict(groups=votes, plan=checksum(batch.PLAN), commitments=digest(proposals))
    fixed = dict(groups=cheap, plan=checksum(plan.SYNTAX))
    use(PRIVATE, obj)
    use(STATIC, fixed)
    use(CHOICES, dict(rows=proposals, sealed=digest(obj), static=digest(fixed), reviews=reviews,
                      diagnostics=diagnostics(base, records)))


def validate_rows(rows, votes):
    signed = {r["parent"]:r for r in read(batch.PLAN)["rows"]}
    first = read(meter.CHOICES)["rows"]
    assert len(votes) == len(first) == len(rows) == 1070
    edits = Counter()
    for ref, initial, verdict in zip(rows, first, votes, strict=True):
        key = verdict["parent"]
        assert key == ref["parent"] == initial["request"]
        assert re.fullmatch("[0-9a-f]{64}", verdict["vote"]) and re.fullmatch("[0-9a-f]{64}", verdict["static"])
        if key not in signed:
            assert len(ref["menu"]) == 1 and verdict["request"] is None
            assert verdict["vote"] == initial["vote"] and verdict["ordinals"] == initial["ordinals"]
            assert not verdict["routes"] and not verdict["rejected"]
            edits["inherited"] += 1
            continue
        assert len(ref["menu"]) > 1 and verdict["request"] == signed[key]["request"]
        values = verdict["ordinals"]
        assert bool(values) == (verdict["reason"] == "request")
        assert [r[0] for r in verdict["routes"]] == values
        used = set()
        for kind in ("routes", "rejected"):
            for ix, a, b in verdict[kind]:
                assert type(ix) is int and 0 <= ix < len(ref["menu"]) and ix not in used
                assert a in grammar.BRANCHES and b in grammar.SOURCES
                assert ref["flags"][ix].startswith("reject:") == (kind == "rejected")
                used.add(ix)
        assert len(used) <= 4
        edits["reviewed"] += 1
        edits["eliminated"] += len(verdict["rejected"])
        edits["changed"] += initial["ordinals"] != values
        edits["withdrawn"] += bool(initial["ordinals"]) and not values
        edits["added"] += not initial["ordinals"] and bool(values)
    assert edits["reviewed"] == batch.N
    return dict(edits)


def summary():
    first = read(meter.SUMMARY)
    old, new = public_cost(meter.COST), public_cost(COST)
    values = checkpoint(old+new, collect())
    votes = read(CHOICES)
    meter.reviewed(votes["reviews"], values["peak"])
    spec = read(batch.PLAN)
    diag = check_diagnostics(votes["diagnostics"], spec["diagnostic"], new)
    questions = {r["request"] for r in spec["rows"]}
    status = {q["request"]:q["status"] for q in new if q["request"] in questions}
    assert len(status) == batch.N
    feedback_peak = sum(int(r["peak"]) for r in new if r["request"] in questions)
    assert feedback_peak + diag["long_peak"] + diag["compact_peak"] == values["peak"] - first["peak"]
    assert all(status[q["request"]] == "ok" for q in votes["rows"] if q["request"] and q["ordinals"])
    counts = validate_rows(read(plan.SYNTAX)["rows"], votes["rows"])
    return dict(requests=batch.N, attempts=len(old)+len(new), diagnostics=diag, **values, **counts,
                status=dict(Counter(status.values())), decisions=dict(Counter(
                    v["reason"] for v in votes["rows"] if v["request"])),
                journal=checksum(COST), original_ledger=checksum(meter.COST),
                proposals=checksum(CHOICES), prior=bank.p.money(bank.PRIOR), cap=bank.p.money(bank.LIMIT),
                estimate_usd=bank.p.money(values["estimated"]), peak_usd=bank.p.money(values["peak"]),
                review_usd=bank.p.money(feedback_peak),
                inclusive_usd=bank.p.money(bank.PRIOR + values["peak"]),
                left_usd=bank.p.money(bank.LIMIT - bank.PRIOR - values["peak"]), cost_scale=bank.p.D)


def run(base=None):
    plan.freeze()
    if base:
        decide(base)
        use(SUMMARY, summary())
    info = summary()
    assert read(SUMMARY) == info
    print("Review", info["status"], info["decisions"], info["inclusive_usd"], info["left_usd"])


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or (args and (len(args) != 2 or args[0] != "--build")):
        raise ValueError("Use --build STAGING or no arguments")
    run(Path(args[1]) if args else None)
