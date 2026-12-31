"""S2R commitments. Superseded requests are billed but never in the replacement sample."""
from __future__ import annotations

from collections import Counter
import csv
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
    assert len(manifest) == 286 and payload["matrix"] == digest(manifest)
    assert payload["matrix"] == "ccfca077d376a9f12609e78a9976f20b6fc79425fe7d31e69aba67f0f46a4f19"
    assert payload["campaign"] == "S2R"
    assert payload["solver"] == digest(json.loads((PUB / "scale3_source_manifest.json").read_bytes()))
    assert payload["retired"] == digest(json.loads((PUB / "scale3_retired.json").read_bytes()))
    _requests(payload)


def _quarantine(jobs, keys):
    # Validate against the published pre-amendment prefix, even after the new run.
    ledger = PUB.parents[1] / "api_cost_ledger.csv"
    with ledger.open(newline="") as stream:
        _, *rows = csv.DictReader(stream)
    old = {r["request_sha256"] for r in rows[:3699]}
    assert len(old) == 3699 and old.isdisjoint(keys)
    assert digest(jobs[3:]) == "266ccd284c714947ba5fd19c1d86ac3d979f350b01a4abc2c4abe8e3b3fcfb48"
    evidence = json.loads((PUB / "scale3_retired.json").read_bytes())
    assert evidence["ids"] == [2654, 3699] and evidence["upper"] == 263896980
    assert evidence["s1"][0] == 31 and evidence["s1_scores"][0] == 28


def _requests(payload):
    jobs = payload["projects"]
    assert tuple(r["uid"] for r in jobs) == PROJECTS
    for r in jobs:
        verify(r)
    keys = [x[0] for r in jobs for x in r["rows"]]
    reserve = sum(r["reserve"] for r in jobs)
    assert len(keys) == len(set(keys)) == 5967
    _quarantine(jobs, keys)
    assert [j["requests"] for j in jobs] == [1788, 1100, 2913, 4, 78, 30, 9, 43, 2]
    assert sum(len(j["batches"]) for j in jobs) == 47
    assert reserve == 32623215300 and reserve + 263896980 < 50_000_000_000
    assert all(0 <= k <= 48 for p in jobs[:3] for key, k in p["counts"].items()
               if bucket(key) == "other")
    print("request lock", len(keys), reserve, digest(payload), flush=True)


def main():
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Replay with no arguments or supply STAGING before inference")
    if len(sys.argv) == 2:
        base = Path(sys.argv[1])
        s = base / "s2r"
        retired = json.loads((PUB / "scale3_retired.json").read_bytes())
        data = dict(campaign="S2R", retired=digest(retired),
                    projects=[snapshot(base, uid) for uid in PROJECTS],
                    solver=digest(json.loads((s / "source.json").read_bytes())),
                    matrix=digest(json.loads((s / "matrix.json").read_bytes())))
        check(data)
        if not LOCK.exists() or "campaign" not in json.loads(LOCK.read_bytes()):
            LOCK.write_text(json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n")
        assert json.loads(LOCK.read_bytes()) == data
    check(json.loads(LOCK.read_bytes()))


if __name__ == "__main__":
    main()
