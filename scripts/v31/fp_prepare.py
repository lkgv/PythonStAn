"""Prepare finite advisory batches, verify strict reply digests and expose only normalized data."""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from dataclasses import asdict

from scripts.v31.fp_directory import DEV, PRIVATE, read, valid_lookup
from scripts.v31.fp_obligations import ScopeBook, job
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.provider import MODEL, cost

from pythonstan.untrusted_llm.fixpoint_prompts import PROTOCOL, compact, decode, digest

PANEL = PUB / "fixpoint_requests.json"
CAL = "fp_cal_01"


def rid(item):
    return digest(MODEL + compact(item))


def use(path, data):
    if path.is_file():
        if compact(json.loads(path.read_text())) != compact(data):
            raise ValueError(f"Refusing to replace a different batch {path.name}")
    else:
        write(path, data)


def save(name, items):
    if not re.fullmatch("fp_[a-z0-9_]+", name):
        raise ValueError("Unexpected batch name")
    use(PRIVATE / (name + ".json"), items)


def submitted(name):
    return json.loads((PRIVATE / (name + ".json")).read_text())


def replies(name, optional=False):
    path = PRIVATE / (name + ".responses.json")
    if optional and not path.exists():
        return {}
    records = json.loads(path.read_text())
    original = submitted(name)
    results = {}
    for j, r in zip(original, records, strict=True):
        key = rid(j)
        assert key == r["request_sha256"] and r["from_real_api"] == 1 and key not in results
        assert r["model"].lower() in (MODEL, "deepseek-v4.1-flash-1214")
        results[key] = r
    return results


def stream(d):
    batches = list(d.batches())
    seeds = list(d.open.items())
    for i, (scopes, request) in enumerate(batches):
        yield dict(role_batch=i, scopes=scopes), request
    for t in ScopeBook(d.prod).tasks():
        assert t.scope in d.prod.defs and t.related
        assert all(q != t.scope and (q in d.prod.defs or q in d.prod.classes) for q in t.related)
        yield dict(task=asdict(t), key=t.key), job(d, t)
    for key, t in seeds:
        yield dict(site=key), d.seed_job(t)


def validate(request):
    assert request["thinking"] is False and request["max_tokens"] <= 512
    size = len(compact(request["messages"]).encode())
    assert size <= 48000 and request["messages"][0]["content"] == PROTOCOL
    return cost(0, size + 4096, request["max_tokens"])


def pack(d):
    rows, items = [], {}
    for row, j in stream(d):
        key = rid(j)
        if key in items:
            raise ValueError("Duplicate prompts")
        items[key] = j
        rows.append(
            dict(**row, request=key, budget=validate(j), label=j["label"], limit=j["max_tokens"])
        )
    return dict(
        prefix=digest(PROTOCOL + "\n" + d.book.prefix), source=d.index.digest, rows=rows
    ), items


def pilot(d):
    roles = [j for _, j in d.batches()]
    seeds = [d.seed_job(t) for t in d.open.values()]
    return [*roles[:2], *seeds[:2]]


def freeze():
    calibration = set()
    panel = {}
    warm = []
    batch = []
    for uid in DEV:
        d = read(uid)
        if uid == 15:
            c = pilot(d)
            save(CAL, c)
            calibration = {rid(j) for j in c}
        record, requests = pack(d)
        if uid == 15:
            assert calibration <= requests.keys()
        planned = [v for k, v in requests.items() if k not in calibration]
        if uid != 15:
            warm.append(planned.pop(0))
        batch.extend(planned)
        panel[str(uid)] = record
        print(
            uid,
            len(requests),
            Counter(r["label"].split(".")[1] for r in record["rows"]),
            Counter(r["task"]["kind"] for r in record["rows"] if "task" in r),
            flush=True,
        )
    seal(panel, warm, batch)


def seal(panel, warm, batch):
    jobs = [*pilot(read(15)), *warm, *batch]
    assert len({rid(j) for j in jobs}) == len(jobs)
    budget = sum(validate(j) for j in jobs)
    plan = dict(
        model=MODEL,
        system=digest(PROTOCOL),
        batches=[CAL, "fp_warm_dev", "fp_initial_dev"],
        projects=panel,
        total=len(jobs),
        budget_nanodollars=budget,
        order=digest(compact([rid(j) for j in jobs])),
    )
    save("fp_warm_dev", warm)
    save("fp_initial_dev", batch)
    use(PANEL, plan)
    print("Sealed", len(jobs), "max reserve", budget / 1e9, flush=True)


def index():
    plan = json.loads(PANEL.read_text())
    assert plan["model"] == MODEL and plan["system"] == digest(PROTOCOL)
    ids = [r["request"] for unit in plan["projects"].values() for r in unit["rows"]]
    assert len(set(ids)) == len(ids) == plan["total"]
    return plan


def collected(plan):
    results = {}
    for b in plan["batches"]:
        fresh = replies(b)
        assert not results.keys() & fresh.keys()
        results.update(fresh)
    assert digest(compact(list(results))) == plan["order"]
    return results


def followups():
    plan = index()
    data = collected(plan)
    jobs = []
    second = {}
    for uid in DEV:
        prod = plan["projects"][str(uid)]
        d = None
        count = 0
        for r in prod["rows"]:
            if "site" not in r:
                continue
            raw = decode(data[r["request"]], ["lookup"])
            if not raw or not valid_lookup(raw["lookup"]):
                continue
            if d is None:
                d = read(uid)
            t = d.open[r["site"]]
            assert rid(d.seed_job(t)) == r["request"]
            j = d.follow_up(t, raw["lookup"])
            jobs.append(j)
            second[r["request"]] = dict(
                request=rid(j),
                label=j["label"],
                ticket=t.ident,
                query_hash=digest(compact(raw["lookup"])),
                budget=validate(j),
            )
            count += 1
        print(uid, count, "requested pages", flush=True)
    assert len(second) == len({rid(j) for j in jobs}) == len(jobs)
    save("fp_follow_dev", jobs)
    use(PUB / "fixpoint_lookups.json", second)
    print("Follow-ups", len(second), "max reserve", sum(v["budget"] for v in second.values()) / 1e9)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    if sys.argv[1:] == ["panel"]:
        freeze()
    elif sys.argv[1:] == ["follow"]:
        followups()
    else:
        raise SystemExit("Use panel or follow")
