"""Precommit all masked multi-candidate menu permutations before observing their responses."""

from __future__ import annotations

import json
import sys
from hashlib import sha256

from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import MODEL, PRIVATE, canonical, cost, money
from scripts.v31.score_open import VARIANTS, responses
from scripts.v31.tickets import materialize

LOCK = PUB / "order_design.json"
RESULT = PUB / "order_choices.json"
QUEUE = PRIVATE / "order.json"


def receipt(job):
    return sha256((MODEL + canonical(job)).encode()).hexdigest()


def request(uid, key, engine, ticket, option):
    order, tools = option.split(".")
    return dict(
        label=f"order.{uid}.{key}.{option}",
        messages=engine.prompt(ticket, order, tools == "1"),
        thinking=False,
        max_tokens=160,
    )


def _same_context(first, next_, tools):
    assert first[0] == next_[0] and first[1]["role"] == next_[1]["role"] == "user"
    a, b = (msg[1]["content"].split("\n") for msg in (first, next_))
    assert a[:2] == b[:2] and len(a) == 4
    assert len(b) == 3 + int(tools) and (not tools or b[3] == a[3])

    def choices(lines):
        return sorted(json.loads(lines[2])["candidates"], key=lambda d: d["id"])

    assert choices(a) == choices(b)


def intent(job):
    return fingerprint({k: v for k, v in job.items() if k != "label"})


def schedule(uid, key, chooser, ticket, prior, queue):
    conditions = {}
    original = f"lens.{uid}.{key}.canonical.1"
    reference = prior[original]
    memo = {intent(reference): reference}
    for opt, name in VARIANTS.items():
        job = request(uid, key, chooser, ticket, opt)
        _same_context(reference["messages"], job["messages"], opt.endswith(".1"))
        wire = intent(job)
        old = f"lens.{uid}.{key}.{opt}"
        if old in prior:
            assert wire == intent(prior[old])
            selected = prior[old]
        elif wire in memo:
            selected = memo[wire]
        else:
            queue.append(job)
            selected = job
        memo[wire] = selected
        conditions[name] = dict(request=receipt(selected), label=selected["label"], wire=wire)
    return dict(
        uid=uid,
        key=key,
        ordered=list(ticket.choices),
        extras=list(ticket.extras),
        conditions=conditions,
    )


def generate():
    prior = {j["label"]: j for j in json.loads((PRIVATE / "lens.json").read_text())}
    queue = []
    plans = []
    for uid in DEV:
        _, engine, index, sched, _ = materialize(uid)
        for key in sorted(sched):
            ticket = index[key]
            if len(ticket.choices) > 1:
                plans.append(schedule(uid, key, engine, ticket, prior, queue))
    assert len(plans) == 236
    assert len({j["label"] for j in queue}) == len(queue)
    return minimize(plans, queue, prior)


def minimize(plans, queue, prior):
    before = {intent(v): v for v in prior.values()}
    # A caller can have multiple same-text expressions at different coordinates.
    unique = {}
    aliases = {}
    for item in queue:
        h = intent(item)
        aliases[item["label"]] = before.get(h) or unique.setdefault(h, item)
    for p in plans:
        for row in p["conditions"].values():
            if (reused := aliases.get(row["label"])) is not None:
                row.update(label=reused["label"], request=receipt(reused))
    ordered = sorted(unique.values(), key=lambda job: sha256(job["label"].encode()).hexdigest())
    held = sum(
        cost(0, len(canonical(j["messages"]).encode()) + 4096, j["max_tokens"]) for j in ordered
    )
    assert held < 3 * 10**9 and all(
        len(canonical(j["messages"]).encode()) <= 48000 for j in ordered
    )
    return plans, ordered, held


def lock():
    plans, queue, held = generate()
    protocol = dict(
        cohort="scheduled multiple candidates",
        tickets=plans,
        new_jobs=len(queue),
        reserved_ceiling=money(held),
        order_digest=fingerprint([receipt(j) for j in queue]),
        controls=["model", "forward", "reverse", "no_tools"],
    )
    for path, obj in ((LOCK, protocol), (QUEUE, queue)):
        if path.exists():
            assert fingerprint(json.loads(path.read_text())) == fingerprint(obj)
        else:
            write(path, obj)
    print("Locked", len(plans), len(queue), money(held), fingerprint(protocol))


def resolve(ticket, engine, info, answers):
    decisions = {}
    for opt, arm in VARIANTS.items():
        rec = info["conditions"][arm]
        j, a = answers[rec["label"]]
        assert intent(j) == rec["wire"] and a["request_sha256"] == rec["request"]
        choice, reason = (
            engine.choose(ticket, a["content"], opt.endswith(".1"))
            if a["status"] == "ok"
            else (None, a["status"])
        )
        decisions[arm] = dict(target=choice, reason=reason)
    return dict(uid=info["uid"], key=info["key"], decisions=decisions)


def decode():
    plans = json.loads(LOCK.read_text())["tickets"]
    answers = responses("lens") | responses("order")
    rows = []
    for uid in DEV:
        _, engine, index, sched, _ = materialize(uid)
        for info in plans:
            if info["uid"] == uid:
                assert info["key"] in sched
                rows.append(resolve(index[info["key"]], engine, info, answers))
    assert len(rows) == 236
    write(RESULT, rows)
    print("Decoded", len(rows), fingerprint(rows))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in (["lock"], ["decode"]):
        raise SystemExit("Choose lock or decode with assertions enabled")
    if sys.argv[1] == "lock":
        lock()
    else:
        decode()
