"""Verify strict and retrospective conditional-map scores against the stored proposal digests."""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.v31.cost_audit import parse
from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.provider import cost, money
from scripts.v31.registry_counts import tables
from scripts.v31.registry_lock import ATTEMPTS, check
from scripts.v31.registry_model import gather
from scripts.v31.replay_registry import load, outcomes
from scripts.v31.trial_tables import store


def audit_fields(result, proof):
    n = result["choices"]
    paths = [tuple(x) for x in result["paths"]]
    hashes = result["field_hashes"]
    assert 0 <= result["well_formed"] == len(paths) == len(hashes) <= n
    assert all(len(bytes.fromhex(h)) == 32 for h in hashes)
    unique = len(set(paths)) == len(paths)
    source = list(zip(paths, hashes, strict=True))
    pairs = [(tuple(c["when"]), fingerprint(c["fields"])) for c in proof["cases"]]
    assert len(set(pairs)) == len(pairs)
    assert sum(h in {x[1] for x in pairs} for h in hashes) == result["fields_match"]
    valid = unique and len(paths) == n and n <= 16
    return valid, paths, hashes, source, pairs


def disposition(result, proof):
    valid, paths, hashes, source, pairs = audit_fields(result, proof)
    n = result["choices"]
    indices = [i for i, pair in enumerate(pairs) if valid and pair in source]
    assert result["primary"]["admitted"] == indices
    merged = valid and n >= 2 and all(paths) and len(set(hashes)) == 1
    assert result["merged"] == merged
    if merged:
        expected = [i for i, p in enumerate(pairs) if p == ((), hashes[0])]
        assert result["recheck"]["admitted"] == expected
    else:
        assert result["recheck"] == result["primary"]


def case(uid, job, item, account, proof):
    q = job["scope"]
    assert item["request"] == job["request"] == account["request_sha256"]
    assert account["experiment"] == job["label"]
    assert item["status"] == account["status"]
    assert account["reserved_usd"] == money(cost(0, job["payload_bytes"] + 4096, 1024))
    if item["status"] != "ok":
        assert not item["choices"]
    disposition(item, proof)
    return dict(
        project=NAMES[uid],
        scope=q,
        requests=1,
        ok=int(item["status"] == "ok"),
        truncated=int(item["status"] == "truncated"),
        cases=item["choices"],
        matching_fields=item["fields_match"],
        proved=len(item["primary"]["admitted"]),
        all_fields_repeat=int(item["merged"]),
        after_recheck=len(item["recheck"]["admitted"]),
        input_tokens=int(account["input_tokens"]),
        cached_tokens=int(account["cache_hit_tokens"]),
        output_tokens=int(account["completion_tokens"]),
    )


def reconcile(plan, proofs, source, ledger):
    expected, _ = check(plan)
    section = ledger[ATTEMPTS : ATTEMPTS + len(expected)]
    records = {r["request_sha256"]: r for r in section}
    assert {k: r["experiment"] for k, r in records.items()} == expected
    rows = []
    assert source.keys() == proofs.keys() == plan["projects"].keys()
    for k, group in plan["projects"].items():
        assert source[k].keys() == proofs[k].keys()
        for job in group["items"]:
            q = job["scope"]
            r = case(int(k), job, source[k][q], records[job["request"]], proofs[k][q])
            rows.append(r)
    return sorted(rows, key=lambda r: (r["project"], r["scope"]))


def reports(data, name):
    return {k: {q: item[name] for q, item in rows.items()} for k, rows in data.items()}


def run(root=None):
    record = root is not None
    plan = load("schedule")
    proofs = load("proofs")
    source = gather(root, plan, proofs) if record else load("decisions")
    rows = reconcile(plan, proofs, source, parse())
    main = outcomes(record, reports(source, "primary"))
    stats, names = tables(plan, proofs, load("cost_ns"), reports(source, "recheck"))
    if record:
        store("registry_decisions", source)
    verify_file(PUB / "registry_recheck.csv", stats, record)
    verify_file(PUB / "registry_recheck_bodies.csv", names, record)
    verify_file(PUB / "registry_requests.csv", rows, record)
    print(
        "Primary cases",
        main["proved_paths"],
        "of",
        main["paths"],
        "retrospective recheck",
        stats[-1]["proved_paths"],
    )
    print(
        "Requests",
        len(rows),
        "truncated",
        sum(r["truncated"] for r in rows),
        "eligible for a second check",
        sum(r["all_fields_repeat"] for r in rows),
    )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions and optionally provide the masked source tree")
    run(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
