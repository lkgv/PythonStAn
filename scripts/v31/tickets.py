"""Blind scheduling first, locked scoring cohort second. Only a fully masked public snippet goes out."""

from __future__ import annotations

import hashlib
import json
import sys
import time

from scripts.v31.native import ART, DEV, NAMES, ROOT, pairs, truth_for, write
from scripts.v31.provider import PRIVATE

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.investigate_v31 import Investigator, canonical_json


def build(uid):
    root = ROOT / f"runs/v31/masked/{uid}"
    raw = json.loads((ART / f"stage0/Target-1B/macro/{uid}.json").read_text())
    t0 = time.perf_counter()
    # First cohort was locked with start-coordinate deduplication. Preserve the lock.
    lens = Lens(root, legacy_locations=True)
    chooser = Investigator(lens, raw["edges"])
    rows = chooser.collect()
    ready = time.perf_counter()
    return raw, chooser, rows, ready - t0


def lock(uid):
    raw, chooser, rows, elapsed = build(uid)
    # No labels are available during proposal generation, ranking, dispatch gating or scheduling.
    latencies = []
    payload = []
    for row in rows:
        s = time.perf_counter_ns()
        chooser.investigate(row)
        latencies.append((time.perf_counter_ns() - s) / 1e6)
        site = row.site
        payload.append(
            dict(
                site=row.key,
                identifier=row.ident,
                scope=site.host.name,
                line=site.node.lineno,
                requested=site.requested,
                kind=site.kind,
                receiver=site.receiver,
                candidates=row.choices,
                menu_weights=row.weights,
                off_menu=chooser.allowed(row)[len(row.choices) :],
            )
        )
    snapshot = canonical_json(payload)
    # Prefer wide unresolved sites subject to a fixed limit, independently for each project.
    ranked = sorted(
        rows, key=lambda row: (-int(len(row.choices) > 1), -min(50, row.weights[0]), row.ident)
    )
    scheduled = [r.ident for r in ranked[:80]]
    result = dict(
        uid=uid,
        project=NAMES[uid],
        snapshot=hashlib.sha256(snapshot.encode()).hexdigest(),
        source=chooser.lens.digest,
        count=len(rows),
        rows=payload,
        scheduled=scheduled,
    )
    p = ART / f"stage2/tickets/{uid}.json"
    if p.exists() and json.loads(p.read_text()) != json.loads(canonical_json(result)):
        raise ValueError("Changed lock " + str(uid))
    write(p, result)
    write(p.with_suffix(".runtime.json"), dict(build_s=elapsed, lookup_ms=latencies))
    return result


def cohort(locked):
    # Construct an explicitly challenge-enriched diagnostic panel after the source-only
    # lock. Keep every unconditioned main budget independent of panel membership.
    obs, _ = truth_for(locked["uid"])
    native = json.loads((ART / f"stage0/Target-1B/macro/{locked['uid']}.json").read_text())
    misses = obs - pairs(native["edges"])
    pool = []
    used = set()
    for r in sorted(locked["rows"], key=lambda r: r["identifier"]):
        key = (r["scope"], r["requested"])
        if key in used:
            continue
        compatible = [
            v for u, v in misses if u == r["scope"] and v.rsplit(".", 1)[-1] == r["requested"]
        ]
        if compatible:
            pool.append(r["identifier"])
            used.add(key)
    return pool


def freeze():
    locks = [lock(uid) for uid in DEV]
    store = {}
    unused = []
    for rec in locks:
        pool = cohort(rec)
        store[str(rec["uid"])] = pool[:5]
        unused.extend((v, str(rec["uid"])) for v in pool[5:])
        print(
            rec["project"],
            rec["count"],
            len(rec["scheduled"]),
            "eligible challenge",
            len(pool),
            flush=True,
        )
    n = sum(len(v) for v in store.values())
    for v, k in sorted(unused)[: 30 - n]:
        store[k].append(v)
    if sum(len(v) for v in store.values()) != 30:
        raise RuntimeError("Insufficient replacement tickets")
    p = ART / "stage2/tickets/diagnostic30.json"
    if p.exists() and store != json.loads(p.read_text()):
        raise ValueError("Cohort changed")
    write(p, store)
    print(
        "Replacement challenge selection",
        {k: len(v) for k, v in store.items()},
        hashlib.sha256(p.read_bytes()).hexdigest(),
    )


def materialize(uid):
    rec = json.loads((ART / f"stage2/tickets/{uid}.json").read_text())
    panel = json.loads((ART / "stage2/tickets/diagnostic30.json").read_text())[str(uid)]
    raw, chooser, rows, _ = build(uid)
    assert chooser.lens.digest == rec["source"]
    index = {r.ident: r for r in rows}
    assert len(index) == len(rows)
    for stored in rec["rows"]:
        t = index[stored["identifier"]]
        assert list(t.choices) == stored["candidates"] and t.key == stored["site"]
    return raw, chooser, index, rec["scheduled"], panel


def requests_for(uid):
    _, chooser, index, sched, panel = materialize(uid)
    jobs = []
    for key in sorted(set(sched + panel)):
        row = index[key]
        variants = [("canonical", True)]
        if key in panel:
            variants.extend((("native", True), ("reverse", True), ("canonical", False)))
        for order, tool in variants:
            label = f"lens.{uid}.{key}.{order}.{int(tool)}"
            jobs.append(
                dict(
                    label=label,
                    messages=chooser.prompt(row, order, tool),
                    thinking=False,
                    max_tokens=160,
                )
            )
    return jobs


def requests():
    jobs = [j for uid in DEV for j in requests_for(uid)]
    if len(jobs) != len({j["label"] for j in jobs}):
        raise RuntimeError("Duplicate identities")
    p = PRIVATE / "lens.json"
    if p.exists() and jobs != json.loads(p.read_text()):
        raise ValueError("Changed prompts")
    write(p, jobs)
    print(len(jobs), "requests", sum(len(canonical_json(j).encode()) for j in jobs), "bytes")
    print("largest prompt", max(len(canonical_json(j).encode()) for j in jobs))
    write(
        ART / "stage2/tickets/prompt_hashes.json",
        {
            j["label"]: hashlib.sha256(canonical_json(j["messages"]).encode()).hexdigest()
            for j in jobs
        },
    )


if __name__ == "__main__":
    if sys.argv[1] == "freeze":
        freeze()
    elif sys.argv[1] == "prepare":
        requests()
    else:
        raise ValueError("Use freeze or prepare")
