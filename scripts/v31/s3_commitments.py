"""Publish hashes, families, budget bounds and the deterministic sample before inference."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

PUB = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
LOCK = PUB / "scale3_request_lock.json"
LARGE = (6, 39, 40)
PROJECTS = LARGE + (15, 17, 23, 28, 41, 46)


def digest(value):
    return sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def family(r):
    if "scopes" in r:
        return "roles"
    if "site" in r:
        return "seeds"
    return r["task"]["kind"]


def bucket(kind):
    kinds = {"seeds": "seed", "roles": "role", "PropertyInvocation": "composite"}
    return kinds.get(kind, "other")


def snapshot(base, uid):
    root = base / "plans"
    plan = json.loads((root / f"requests-{uid}.json").read_bytes())
    proof = json.loads((root / f"screen-{uid}.json").read_bytes())
    assert digest(plan) == proof["digest"]
    assert plan["batches"] == proof["batches"]
    details = [[r["request"], family(r), r["budget"], r["limit"], r["chars"]] for r in plan["rows"]]
    return dict(proof, model=plan["model"], source=plan["source"], system=plan["system"], rows=details)


def verify(r):
    uid, requests = r["uid"], r["rows"]
    assert r["model"] == "deepseek-flash" and r["requests"] == len(requests)
    assert Counter(t for _, t, *_ in requests) == r["counts"]
    assert sum(x[2] for x in requests) == r["reserve"]
    assert all(len(h) == 64 and min(cost, limit, size) > 0 for h, _, cost, limit, size in requests)
    check_batches(r, uid, requests)


def check_batches(r, uid, requests):
    offset = 0
    for i, b in enumerate(r["batches"]):
        assert b["name"] == f"fp_s3_{uid}_{i:03d}"
        n = b["items"]
        assert 1 <= n <= (185 if i else 1)
        assert b["order"] == digest([x[0] for x in requests[offset:offset+n]])
        offset += n
    assert offset == len(requests)
    if uid in LARGE:
        for category, n in (("seed", 2), ("composite", 2), ("role", 1), ("other", 1)):
            keys = sorted(h for h, kind, *_ in requests if bucket(kind) == category)
            assert len(keys) >= n and r["samples"][category] == keys[:n]
    else:
        assert not r["samples"]


def check(payload):
    manifest = json.loads((PUB / "scale3_matrix_plan.json").read_bytes())
    assert len(manifest) == 223 and payload["matrix"] == digest(manifest)
    assert len(payload["solver"]) == 64
    jobs = payload["projects"]
    assert tuple(r["uid"] for r in jobs) == PROJECTS
    for r in jobs:
        verify(r)
    keys = [x[0] for r in jobs for x in r["rows"]]
    reserve = sum(r["reserve"] for r in jobs)
    assert len(keys) == len(set(keys)) == 5703
    assert reserve == 30956997600 <= 50_000_000_000
    print("request lock", len(keys), reserve, digest(payload), flush=True)


def main():
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Replay with no arguments or supply STAGING before inference")
    if len(sys.argv) == 2:
        base = Path(sys.argv[1])
        s = base / "s1"
        data = dict(projects=[snapshot(base, uid) for uid in PROJECTS],
                    solver=digest(json.loads((s / "source.json").read_bytes())),
                    matrix=digest(json.loads((s / "matrix.json").read_bytes())))
        check(data)
        if not LOCK.exists():
            LOCK.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
        assert json.loads(LOCK.read_bytes()) == data
    check(json.loads(LOCK.read_bytes()))


if __name__ == "__main__":
    main()
