"""Produce the fixed second-round challenges from production syntax and prior proposals."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
import csv
import sys

from scripts.s3 import feedback_budget as batch, feedback_grammar as grammar, live_budget as bank
from scripts.s3 import live_plan, live_ledger
from scripts.v31 import s3_claims, s3_directory
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.s3_freeze import checksum

SYNTAX = batch.PUB/"scale3_c_review_syntax.json"
read = batch.read


def prepare(base, uid):
    assert uid in bank.UIDS
    data = s3_directory.get(base, uid)
    candidates = {v[0].key:v for v in s3_claims.candidates(data, panel=uid in s3_directory.PANEL)}
    questions = {r["request"]:r for r in read(base/f"plans/requests-{uid}.json")["rows"]}
    chapter = read(bank.HOME/f"chapter-{uid}.json")
    generated, public = [], []
    for row in chapter:
        meta = row["info"]
        assert meta["uid"] == uid and meta["request"] == bank.signature(row["job"])
        assert meta["menu"] == digest(row["menu"]) and meta["candidates"] == len(row["menu"])
        old = meta["original"]
        proof = candidates[questions[old]["key"]]
        facts = grammar.packet(data.prod, row, proof)
        generated.append(facts)
        aliases = [digest([old, canonical(q)]) for q in row["menu"]]
        public.append(dict(parent=meta["request"], original=old, uid=uid,
                           flags=facts["flags"], rank=facts["rank"], menu=aliases, proof=digest(facts)))
    use(bank.HOME/f"syntax-{uid}.json", dict(facts=generated, rows=public))
    print(uid, len(public), sum(len(p["menu"]) for p in public), digest(public), flush=True)


def validate(rows):
    info = read(live_plan.PLAN)
    assert len(info["rows"]) == len(rows) == 1070
    counted = Counter()
    for row, r in zip(rows, info["rows"], strict=True):
        assert (row["uid"], row["parent"], row["original"]) == (r["uid"], r["request"], r["original"])
        assert len(row["flags"]) == len(row["menu"]) == r["candidates"]
        assert all(re.fullmatch("[0-9a-f]{64}", q) for q in row["menu"]+[row["proof"]])
        assert all(re.fullmatch("(compatible|unknown:[a-z_]+|reject:[a-z_]+)", f) for f in row["flags"])
        indices = [i for i, f in enumerate(row["flags"]) if not f.startswith("reject:")]
        assert sorted(row["rank"]) == indices
        assert [row["flags"][i] == "compatible" for i in row["rank"]] == sorted(
            (row["flags"][i] == "compatible" for i in indices), reverse=True)
        counted.update(row["flags"])
    assert sum(len(row["menu"]) > 1 for row in rows) == batch.N
    return dict(counted)


def syntax(build=False):
    if build:
        rows = [r for uid in bank.UIDS for r in read(bank.HOME/f"syntax-{uid}.json")["rows"]]
        use(SYNTAX, dict(rows=rows, counts=validate(rows)))
    data = read(SYNTAX)
    assert data["counts"] == validate(data["rows"])
    print("Ordinary checks", data["counts"], checksum(SYNTAX), flush=True)
    return data["rows"]


def create(rows):
    parent = read(live_ledger.PRIVATE)
    assert digest(parent) == read(live_ledger.CHOICES)["sealed"]
    jobs, details, visited = [], [], []
    for uid in bank.UIDS:
        chapter = read(bank.HOME / f"chapter-{uid}.json")
        hints = read(bank.HOME / f"syntax-{uid}.json")["facts"]
        for row, hint in zip(chapter, hints, strict=True):
            meta = row["info"]
            static = rows[len(visited)]
            assert static["parent"] == meta["request"] and static["proof"] == digest(hint)
            assert bank.signature(row["job"]) == meta["request"] and digest(row["menu"]) == meta["menu"]
            visited.append(meta["original"])
            if meta["candidates"] == 1:
                continue
            vote = parent["groups"][str(uid)][meta["original"]]
            job = grammar.dialogue(row["job"], meta["original"], vote, hint)
            assert not live_plan.BLOCK.search(job["messages"][-1]["content"])
            request = bank.signature(job)
            details.append(dict(uid=uid, parent=meta["request"], request=request, hold=batch.price(job),
                                original=meta["original"], prior=digest(vote), limit=batch.UPPER, prompt_bytes=len(
                                    bank.p.canonical(job["messages"]).encode())))
            jobs.append(job)
    assert len(visited) == len(rows)
    return jobs, details


def failures():
    with live_ledger.COST.open(newline="") as f:
        return {r["request"] for r in csv.DictReader(f) if r["uid"] != "0" and r["status"] == "truncated"}


def retest(old, experiment):
    assert experiment in ("long", "compact")
    return dict(old, label="c_"+experiment+"."+old["label"].split(".")[-1],
                thinking=experiment == "long", max_tokens=batch.UPPER if experiment == "long" else batch.SHORT)


def length_cases():
    rows, jobs, selected = [], [], failures()
    for uid in bank.UIDS:
        for row in read(bank.HOME/f"chapter-{uid}.json"):
            base, orig = row["job"], row["info"]
            if orig["request"] not in selected:
                continue
            assert orig["request"] == bank.signature(base)
            for variant in ("long", "compact"):
                job = retest(base, variant)
                assert job["messages"] == base["messages"]
                jobs.append(job)
                rows.append(dict(uid=uid, original=orig["original"], parent=orig["request"], variant=variant,
                                 request=bank.signature(job), limit=job["max_tokens"], hold=batch.price(job),
                                 prompt_bytes=len(bank.p.canonical(job["messages"]).encode())))
    return jobs, rows


def check_lengths(rows):
    selected = failures()
    first = read(live_plan.PLAN)["rows"]
    tasks = [(r, x) for r in first if r["request"] in selected for x in ("long","compact")]
    assert len(rows) == 2*len(selected)
    for (r, variant), retry in zip(tasks, rows, strict=True):
        assert retry["variant"] == variant and retry["parent"] == r["request"]
        assert r["uid"] == retry["uid"] and r["original"] == retry["original"]
        assert retry["limit"] == (batch.UPPER if variant == "long" else batch.SHORT)
        assert retry["hold"] == bank.p.cost(0, retry["prompt_bytes"]+4096, retry["limit"])
        assert r["hold"] == bank.p.cost(0, retry["prompt_bytes"]+4096, live_plan.LIMIT)
        assert re.fullmatch("[a-f0-9]{64}", retry["request"])


def summary(items, rows, diagnostic):
    check_lengths(diagnostic)
    records = diagnostic + items
    assert len(records) == len({r["request"] for r in records})
    first = read(live_ledger.CHOICES)
    prior = {q["request"]: q["vote"] for q in first["rows"]}
    assert len(items) == len(set(r["request"] for r in items)) == batch.N
    for ref, item in zip([r for r in rows if len(r["menu"]) > 1], items, strict=True):
        assert item["parent"] == ref["parent"] and item["prior"] == prior[ref["parent"]]
        assert item["original"] == ref["original"] and ref["uid"] == item["uid"]
        assert item["limit"] == batch.UPPER and 0 < item["prompt_bytes"] <= 48000
        assert item["hold"] == bank.p.cost(0, item["prompt_bytes"] + 4096, batch.UPPER)
        assert re.fullmatch("[a-f0-9]{64}", item["request"])
    held = sum(row["hold"] for row in records)
    assert bank.PRIOR + read(batch.BILL)["peak"] + held <= bank.LIMIT
    return dict(rows=items, diagnostic=diagnostic, amendment=checksum(batch.AMEND),
                timeout=batch.TIMEOUT, long_limit=batch.UPPER, compact_limit=batch.SHORT, first=checksum(live_plan.PLAN), cap=bank.LIMIT, model=bank.p.MODEL,
                grammar=checksum(Path(grammar.__file__)), generator=checksum(Path(__file__)),
                ledger=checksum(batch.BILL), protocol=checksum(batch.AUTH), syntax=checksum(SYNTAX),
                first_choices=checksum(live_ledger.CHOICES), transport=checksum(Path(batch.__file__)),
                decoder=checksum(Path(__file__).with_name("feedback_ledger.py")), hold=held,
                cost_scale=bank.p.D, requests=batch.N, inherited=1070-batch.N)


def freeze(build=False):
    rows = syntax()
    if build:
        jobs, items = create(rows)
        extra, diagnostic = length_cases()
        use(batch.JOBS, extra + jobs)
        use(batch.PLAN, summary(items, rows, diagnostic))
        if not batch.LOCK.exists():
            batch.LOCK.write_text(checksum(batch.PLAN))
        assert batch.LOCK.read_text().strip() == checksum(batch.PLAN)
    signed = read(batch.PLAN)
    assert summary(signed["rows"], rows, signed["diagnostic"]) == signed
    print("Review batch", checksum(batch.PLAN), len(signed["rows"]), len(signed["diagnostic"]), bank.p.money(signed["hold"]))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__:
        raise ValueError("Run with assertions")
    if len(args) >= 3 and args[0] == "--prepare":
        for u in map(int, args[2:]):
            prepare(Path(args[1]), u)
    elif args in (["--syntax"], ["--check-syntax"]):
        syntax(args == ["--syntax"])
    elif args in ([], ["--build"]):
        freeze(bool(args))
    else:
        raise ValueError("Use --prepare STAGING PROJECT ..., --syntax, --check-syntax, --build or no arguments")
