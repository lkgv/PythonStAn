"""Reconcile signed nominations, immutable comparison prefixes and metered calls.

Only the collect command uses private development evidence. It joins signed
decisions to a separate observation panel. Both commands check the public
plan digests, request manifests, disjoint journal intervals and the CSVs.
The results describe nominations. Only the coupled receipts measure exports.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
IDS = (6, 15, 17, 23, 28, 39, 40, 41, 46)
BASIS = "020db3bb7d9b2f5b7870b410f6f9e371662a868d8f7fe575c5920424975336e2"
PLANS = {
    9: "7989c9ba0d8bb06b46b54ad963361ddb13c58aa7120d540d83e362b0d6b282f8",
    10: "fc228b44487e32bac4e8c99a9b53614c86e8bce9a3364f0056805121e0dc3bd8",
    11: "734299aebef74697635c2f1c5e7225fa5c4001b3d6b354daf97312fdb7c42176",
    12: "3cc2822d61335c3d80496813b17c4dda8ba3dfe5536fbd0e85605546d93f1544",
    13: "d8ed8e6be561bda7d317439037ec0a839a88777231d5d8f19a72e285db2acedb",
    14: "93921db4cb18ae5687f8b78df9466783378d4e6930a097c27364c1f905398dcd",
    15: "dcccb5ce100af5e90758594ed94a1bec9732d7e316a9ab0de09552387575271a",
    24: "b87019863f90798810d73e2739e6179613a7bcf553a9a45e5e301eff99dc7e29",
}


def hexdigest(p):
    return sha256(p.read_bytes()).hexdigest()


def read(p, key=None):
    if key is not None:
        assert hexdigest(p) == key, p
    return json.loads(p.read_bytes())


def table(p):
    with p.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def emit(p, rows):
    with p.open("x", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def lock(w):
    return read(PUB / f"scale3_agile_e{w}_lock.json", PLANS[w])


def options(w):
    if w == 24:
        return ("Model", "Add", "Veto", "Baseline", "Core", "Wide")
    return ("Model", "Core", "Expand", "Veto", "Baseline") if w == 13 else ("Model", "Core", "Wide")


def tri(k):
    post = "" if k == "Model" else k
    return k, "Allocate" + post, "Hash" + post


def arms(w):
    return (*[x for k in options(w) for x in tri(k)], "Scan")


def ledger(w, seen, requests):
    idx = lock(w)
    assert idx["limit"] == 32768 and idx["model"] == "deepseek-flash"
    assert idx["budget"] == 50_000_000_000 and idx["ceiling"] == 200_000_000_000
    assert sorted(e["uid"] for e in idx["source"]) == list(IDS)
    n = Counter()
    for name, part in sorted(idx["parts"].items()):
        assert name.startswith(f"sketch{w:02}") and len(name) == 10
        path = PUB / f"scale3_agile_{name}.json"
        plan = read(path, part["sha256"])
        assert all(plan[k] == v for k, v in idx.items() if k != "parts")
        assert part["start"] == plan["start"] == n["requests"]
        slots = {item["request"]: item for item in plan["requests"]}
        records = table(path.with_name(path.stem + "_cost.csv"))
        assert len(records) == part["size"] == len(slots) == len(plan["requests"])
        assert part["upper"] == sum(q["hold"] for q in slots.values())
        assert part["choices"] == sum(q["choices"] for q in slots.values())
        for r in records:
            q = slots.pop(r["request"])
            assert q["uid"] in IDS and all(
                str(q[k]) == r[k] for k in ("uid", "shape", "group", "choices")
            )
            assert r["model"] == idx["model"] and r["status"] in ("ok", "invalid_json", "truncated")
            v = {
                k: int(r[k])
                for k in (
                    "attempt",
                    "held",
                    "input",
                    "hit",
                    "output",
                    "reasoning",
                    "peak",
                    "estimate",
                    "valid",
                    "picked",
                    "choices",
                )
            }
            assert v["attempt"] not in seen and r["request"] not in requests
            seen.add(v["attempt"])
            requests.add(r["request"])
            assert (
                0 <= v["hit"] <= v["input"] and 0 <= v["reasoning"] <= v["output"] <= idx["limit"]
            )
            assert v["peak"] == 6 * v["hit"] + 300 * (v["input"] - v["hit"]) + 1200 * v["output"]
            assert 0 <= v["estimate"] <= v["peak"] <= v["held"] == q["hold"]
            assert 0 <= v["picked"] <= v["choices"] and v["valid"] in (0, 1)
            if v["valid"]:
                assert r["status"] == "ok" and r["finish"] == "stop"
            else:
                assert not v["picked"]
            if r["status"] == "truncated":
                assert r["finish"] == "length"
            n.update(
                requests=1,
                valid=v["valid"],
                truncated=int(r["status"] == "truncated"),
                nonempty=int(v["picked"] > 0),
                choices=v["choices"],
                reasoning=v["reasoning"],
                inputs=v["input"],
                outputs=v["output"],
                peak=v["peak"],
                estimated=v["estimate"],
            )
        assert not slots
    assert n["requests"] == idx["total"] == sum(x["cards"] for x in idx["source"])
    print(f"E{w}", dict(n), flush=True)
    return n


def identity(r):
    return r["h"], tuple(r["z"]), r["wire"], r["target"]


def schedule(root, w, u):
    idx = lock(w)
    d = root / f"sketch{w:02}"
    signed = read(d / "directions.json")
    assert signed["lock"] == PLANS[w]
    m = root / f"bridge{w:02}"
    pool = read(m / f"{u}.json", read(m / "manifest.json", idx["inventory"])["files"][str(u)])
    if w in (13, 24):
        # This is the whole union across the first two passes. The new review
        # modifies a subset without exposing the review sites to either control.
        m = root / "basis06"
        basis = read(m / f"{u}.json", read(m / "order.json", BASIS)["orders"][str(u)])
        order = basis["rank"]
        rows = basis["rows"]
    else:
        order = pool["orders"]
        rows = pool["eligible"]
    index = {identity(x): i for i, x in enumerate(rows)}
    assert len(index) == len(rows)
    prior = {}
    for k in arms(w):
        p = d / f"{u}.{k}.json"
        data = read(p, signed["files"][p.name])
        assert (data["uid"], data["arm"], data["lock"]) == (u, k, PLANS[w])
        if w in (13, 24):
            vec = data["rows"]
            assert len(vec) == sum(len(q[3]) for q in data["queries"])
            if w == 24 and k in {"Baseline", "AllocateBaseline", "Scan"}:
                old = {"Baseline": "Model", "AllocateBaseline": "Allocate"}.get(k, k)
                before = root / "sketch13"
                prev = read(
                    before / f"{u}.{old}.json",
                    read(before / "directions.json")["files"][f"{u}.{old}.json"],
                )
                assert prev["queries"] == data["queries"] and prev["rows"] == vec
        else:
            vec = [index[identity(x)] for x in data["rows"]]
            assert [rows[i] for i in vec] == data["rows"]
        assert len(vec) == len(set(vec)) and all(type(i) is int and 0 <= i < len(rows) for i in vec)
        if k == "Scan":
            assert len(rows) == len(vec)
        for name in ("Allocate", "Hash"):
            if k.startswith(name):
                assert sorted(order[name][: len(vec)]) == sorted(vec)
        prior[k] = vec
        yield k, [rows[i] for i in vec], hexdigest(p)
    for key in options(w):
        assert len({len(prior[arm]) for arm in tri(key)}) == 1


def collect(root, w):
    for u in IDS:
        xg = read(root / f"diagnostic/post_{u}_s6xg.json")
        old = read(root / f"diagnostic/post_{u}_s6p.json")
        obs = set(map(tuple, xg["ids"]))
        early = set(map(tuple, old["E"]))
        late = set(map(tuple, xg["E"]))
        direct = read(root.parent / f"d-analysis-score/original850_{u}.json")["direct"]
        same = {(q[0], tuple(q[1:-1]), q[-1]) for q in direct}
        data = {}
        for k, selection, sha in schedule(root, w, u):
            props = {(r["h"], r["target"]) for r in selection}
            span = {(h, t) for h, z, wire, t in map(identity, selection) if (h, z, t) in same}
            data[k] = (len(selection), props, span, sha)
        for k, (num, pairs, span, sha) in data.items():
            base = next((tri(x)[1] for x in options(w) if k in tri(x)), "Allocate")
            ref = data[base][1]
            hist = data["Baseline"][1] if w in (13, 24) else data["Model"][1]
            yield dict(
                wave=w,
                uid=u,
                arm=k,
                control=base,
                labels=len(obs),
                offers=num,
                pairs=len(pairs),
                hits=len(pairs & obs),
                aligned=len(span & obs),
                beyond_s6p=len((pairs - early) & obs),
                beyond_s6xg=len((pairs - late) & obs),
                added=len(pairs - ref),
                removed=len(ref - pairs),
                gain=len((pairs - ref) & obs),
                loss=len((ref - pairs) & obs),
                new_hit=len((pairs - hist) & obs),
                lost_hit=len((hist - pairs) & obs),
                directions_sha=sha,
            )


def check(w, rows):
    assert len(rows) == len(IDS) * len(arms(w))
    index = {(int(r["uid"]), r["arm"]): r for r in rows}
    totals = {a: Counter() for a in arms(w)}
    for u in IDS:
        for k in arms(w):
            item = index[u, k]
            assert int(item["wave"]) == w
            base = next((tri(a)[1] for a in options(w) if k in tri(a)), "Allocate")
            assert item["control"] == base
            sha = item["directions_sha"]
            assert len(sha) == 64 and len(bytes.fromhex(sha)) == 32
            r = {
                a: int(v) for a, v in item.items() if a not in ("arm", "control", "directions_sha")
            }
            assert min(r.values()) >= 0
            assert r["pairs"] <= r["offers"] and r["hits"] <= min(r["labels"], r["pairs"])
            assert max(r["aligned"], r["beyond_s6p"], r["beyond_s6xg"]) <= r["hits"]
            if k != "Scan":
                assert r["offers"] == int(index[u, base]["offers"])
            assert r["offers"] <= int(index[u, "Scan"]["offers"])
            assert r["pairs"] <= int(index[u, "Scan"]["pairs"])
            assert r["hits"] <= int(index[u, "Scan"]["hits"])
            assert r["gain"] <= r["added"] and r["loss"] <= r["removed"]
            hist = "Baseline" if w in (13, 24) else "Model"
            for x, b, plus, minus in (
                ("pairs", base, "added", "removed"),
                ("hits", base, "gain", "loss"),
                ("hits", hist, "new_hit", "lost_hit"),
            ):
                assert r[x] - int(index[u, b][x]) == r[plus] - r[minus]
                assert r[plus] <= r[x] and r[minus] <= int(index[u, b][x])
            totals[k].update(r)
    assert totals["Model"]["labels"] == 6716
    if w not in (13, 24):
        assert totals["Scan"]["offers"] == sum(
            item["choices"] for item in lock(w)["parts"].values()
        )
    else:
        assert totals["Scan"]["offers"] == 39647
    if w == 24:
        prev = {
            (int(r["uid"]), r["arm"]): r for r in table(PUB / "scale3_agile_e13_candidates.csv")
        }
        for u in IDS:
            for scheme, old in (
                ("Baseline", "Model"),
                ("AllocateBaseline", "Allocate"),
                ("Scan", "Scan"),
            ):
                for field in ("offers", "pairs", "hits", "aligned", "beyond_s6xg"):
                    assert int(index[u, scheme][field]) == int(prev[u, old][field])
    print("arm offers pairs hits same-site beyond-Xg gained lost new-old dropped-old")
    for k, t in totals.items():
        print(
            k,
            *(
                t[p]
                for p in (
                    "offers",
                    "pairs",
                    "hits",
                    "aligned",
                    "beyond_s6xg",
                    "gain",
                    "loss",
                    "new_hit",
                    "lost_hit",
                )
            ),
        )


def main(argv):
    assert __debug__ and len(argv) in (2, 3)
    op = argv[0]
    last = int(argv[1])
    assert last in PLANS
    assert (op == "collect" and len(argv) == 3) or (op == "verify" and len(argv) == 2)
    seen = set()
    requests = set()
    paid = 12_826_036_488
    for w in sorted(x for x in PLANS if x <= last):
        n = ledger(w, seen, requests)
        paid += n["peak"]
        path = PUB / f"scale3_agile_e{w}_candidates.csv"
        if op == "collect":
            rows = list(collect(Path(argv[2]), w))
            check(w, rows)
            if path.exists():
                assert table(path) == [{k: str(v) for k, v in r.items()} for r in rows]
            else:
                emit(path, rows)
        else:
            check(w, table(path))
    assert seen == set(range(7093, 7093 + len(seen)))
    assert paid <= 50_000_000_000 and paid + 47_706_986_082 <= 200_000_000_000
    print(
        "through",
        last,
        "new calls after E5",
        len(seen),
        "discovery nano-USD",
        paid,
        "cumulative nano-USD",
        paid + 47_706_986_082,
    )


if __name__ == "__main__":
    main(sys.argv[1:])
