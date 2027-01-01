"""Seal linked direct and reversed presentations. No outcome joins or network operations."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.s3 import agile_library_cards as card
from scripts.s3.agile_queries import immutable
from scripts.v31.s3_tables import read

c = card.c
m = card.m
p = card.p
DOC = "SCALE3_AGILE_PAIRED_PLAN.md"
FILE = m.PUB / "scale3_agile_paired.json"
SALT = "native-production-order-1"
CHUNK = 200
SRC = Path(__file__)
LOCAL = m.HOME / "duplex"


def sha(path):
    return p.sha(path.read_bytes())


def hash_of(data):
    return p.sha(p.canonical(data).encode())


def serial(path, x):
    immutable(path, (p.canonical(x) + "\n").encode())


def name(i):
    assert type(i) is int and 0 <= i < 100
    return f"duo{i:02d}"


def common():
    return dict(
        salt=SALT,
        previous=m.C_BILL,
        ceiling=m.bank.LIMIT,
        model=p.MODEL,
        kit=p.DIGEST,
        limit=m.MAX_OUT,
        transport=sha(Path(m.__file__)),
        system=p.sha(card.SYSTEM.encode()),
        protocol_file=DOC,
        protocol=sha(m.PUB / DOC),
        catalog=sha(c.FILE),
        producer=sha(SRC),
        lookup=sha(Path(c.__file__)),
        display=sha(Path(card.__file__)),
        mask=sha(Path(card.clean.__file__)),
        strategy=sha(SRC.with_name("agile_paired_controls.py")),
    )


def package(series, uid, n, pair, key, txt):
    # Associate each body with one orientation in one presentation equivalence class.
    j = dict(
        label="d_" + series + "." + hash_of([SALT, uid, key])[:36],
        messages=txt,
        thinking=True,
        max_tokens=m.MAX_OUT,
    )
    assert 2 <= n <= 32 and uid in c.NINE and key == hash_of(txt)
    return j, dict(
        uid=uid, size=n, pair=pair, question=key, request=m.bank.signature(j), hold=m.price(j)
    )


def coalesce(rows):
    lookup = {}
    alias = {}
    for item, questions in rows:
        gid = item["group"]
        if questions is None:
            assert len(item["choices"]) == 1
            continue
        assert gid not in alias and len(questions) == 2
        uid = item["uid"]
        opts = item["choices"]
        assert uid in c.NINE and 2 <= len(opts) <= 32
        bodies = [json.loads(q[1]["content"]) for q in questions]
        assert all(q[0] == dict(role="system", content=card.SYSTEM) for q in questions)
        menus = [body.pop("options") for body in bodies]
        for m1 in menus:
            assert [s.pop("id") for s in m1] == [f"C{i + 1}" for i in range(len(opts))]
        assert bodies[0] == bodies[1] and menus[1] == menus[0][::-1]
        assert [s["target"] for s in menus[0]] == [r["target"] for r in opts]
        keys = list(map(hash_of, questions))
        assert keys[0] != keys[1]
        pair = hash_of([uid, *sorted(keys)])
        # Equal program evidence and options can recur at another expression.
        # The project and both full messages must match. Reuse no other evidence.
        row = {h: q for h, q in zip(keys, questions, strict=True)}
        assert lookup.setdefault(pair, (uid, len(opts), row)) == (uid, len(opts), row)
        alias[gid] = dict(uid=uid, pair=pair, forward=keys[0], reverse=keys[1])
    return lookup, alias


def queues(lookup):
    ranked = sorted(lookup, key=lambda k: hash_of([SALT, "delivery", k]))
    for i in range(0, len(ranked), CHUNK):
        batch = ranked[i : i + CHUNK]
        label = name(i // CHUNK)
        jobs = []
        records = []
        for key in batch:
            uid, n, by = lookup[key]
            for h, txt in sorted(by.items()):
                job, info = package(label, uid, n, key, h, txt)
                jobs.append(job)
                records.append(info)
        yield label, jobs, records


def audit(dest, entries):
    assert all(dest[k] == v for k, v in common().items())
    assert dest["questions"] == hash_of(entries)
    cards = dest["aliases"]
    seen = {}
    for key, r in entries.items():
        assert r["question"] == key
        assert type(r["size"]) is int and 2 <= r["size"] <= 32
        assert r["uid"] in c.NINE and r["hold"] > 0
        assert seen.setdefault(r["request"], key) == key
    assert len(cards) == 5963 and len(entries) == 2 * dest["pairs"]
    used = set()
    for group, b in cards.items():
        x, y = b["forward"], b["reverse"]
        assert x != y and len(group) == 32
        assert entries[x]["size"] == entries[y]["size"]
        assert entries[x]["uid"] == entries[y]["uid"] == b["uid"]
        assert entries[x]["pair"] == entries[y]["pair"] == b["pair"]
        assert hash_of([b["uid"], *sorted([x, y])]) == b["pair"]
        used.update([x, y])
    assert used == set(entries)
    return dest


def verify():
    c.verify(read(c.FILE))
    dest = read(FILE)
    blocks = dest["blocks"]
    assert list(blocks) == [name(i) for i in range(len(blocks))]
    entries = {}
    for batch, meta in blocks.items():
        path = m.PUB / f"scale3_agile_{batch}.json"
        assert sha(path) == meta["plan"]
        info = read(path)
        assert info["series"] == batch
        assert all(info[k] == v for k, v in common().items())
        assert len(info["requests"]) == meta["count"] <= 2 * CHUNK
        for ask in info["requests"]:
            assert ask["question"] not in entries
            entries[ask["question"]] = ask
    return audit(dest, entries)


def read_all(folder, stage):
    docs = c.receipts(folder)
    assert docs == read(c.FILE)["receipts"]
    rows = []
    for uid in c.NINE:
        new = list(card.raw_blocks(folder, stage, uid, docs))
        print("source", uid, len(new), flush=True)
        rows.extend(new)
    assert len(rows) == 12619 and sum(len(v["choices"]) for v, _ in rows) == 43652
    return rows


def seal(folder, stage):
    LOCAL.mkdir(parents=True, exist_ok=True, mode=0o700)
    rows = read_all(folder, stage)
    lookup, aliases = coalesce(rows)
    choices = {r["group"]: r for r, _ in rows}
    assert len(choices) == len(rows)
    serial(LOCAL / "menus.json", choices)
    blocks = {}
    entries = {}
    manifest = common()
    for b, jobs, receipts in queues(lookup):
        panel = dict(series=b, **manifest, requests=receipts)
        serial(m.HOME / (b + ".json"), jobs)
        path = m.PUB / f"scale3_agile_{b}.json"
        serial(path, panel)
        stamp = sha(path)
        immutable(m.HOME / (b + ".sha256"), (stamp + "\n").encode())
        assert m.load_series(b, stamp) == jobs
        blocks[b] = dict(plan=stamp, count=len(jobs))
        entries.update({r["question"]: r for r in receipts})
        print("sealed", b, len(jobs), stamp, flush=True)
    result = dict(
        **manifest,
        aliases=aliases,
        blocks=blocks,
        menus=hash_of(choices),
        pairs=len(lookup),
        questions=hash_of(entries),
    )
    serial(FILE, audit(result, entries))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    if len(sys.argv) == 4 and sys.argv[1] == "--seal":
        seal(*map(Path, sys.argv[2:]))
    elif sys.argv[1:] != ["--check"]:
        raise SystemExit("Use --check or --seal CATALOG_ROOT STAGE")
    rec = verify()
    print("pairs", rec["pairs"], "attempts", 2 * rec["pairs"], "blocks", len(rec["blocks"]))
