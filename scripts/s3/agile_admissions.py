"""Join every extra C admission to its exact prior native and client target."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import claim_evidence as ev, trial_checkpoint as cp
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import lines
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import read

FILE = PUB / "scale3_c_extra_admissions.json"


def prior(row, stmt, target):
    (site,) = [s for s in row["projection"]["sites"] if s["stmt"] == stmt]
    span, host = site["span"], site["scope"]
    point = host, target, span[0]
    return dict(
        span=span,
        host=host,
        native=target in site["exact"],
        raw=point in lines(row["raw"]),
        export=point in lines(row["edges"]),
        owner=any(c == target for _, c in site["owned"]),
    )


def collect(base):
    summary = read(cp.FILE)
    requests = {(g["uid"], g["mode"]): g["rows"] for g in read(ev.EVIDENCE)}
    for group in summary:
        if group["mode"] != "full":
            continue
        uid = group["uid"]
        before, after = group["outcomes"][3:5]
        log = read(base / f"s6c_search/{uid}_full_L_200.json")
        approved = [
            (i, why, n)
            for phase, i, r, why, n in log["events"]
            if phase == "directed" and r == "verified"
        ]
        assert sum(n for _, _, n in approved) == after["directed_admitted"]
        if not approved:
            continue
        old, new = [read(base / f"s6c/full/{uid}/{label}_200.json") for label in ("-V", "L")]
        assert before["receipt"] == digest(old) and after["receipt"] == digest(new)
        proof = read(base / f"s6c_proof/full/{uid}/L_200.json")
        assert digest(proof) == after["score"] and proof["execution"]["proof"]["ever"] == 0
        for stmt, family, n in approved:
            (query,) = [(key, r) for key, r in requests[uid, "full"].items() if stmt in r["sites"]]
            key, r = query
            ((_host, _kind, _span, members),) = [
                q
                for q in new["queries"]
                if q[1] == ev.KIND
                and digest((canonical(q[0]), *map(int, q[2].split(".")))) == r["span"]
            ]
            (target,) = members
            assert ev.opaque(key, members) == r["members"]
            yield dict(
                uid=uid,
                stmt=stmt,
                n=n,
                family=family,
                request=key,
                target=target,
                before=prior(old, stmt, target),
                after=prior(new, stmt, target),
                score=after["score"],
            )


def validate(rows):
    requests = {(g["uid"], g["mode"]): g["rows"] for g in read(ev.EVIDENCE)}
    groups = {g["uid"]: g for g in read(cp.FILE) if g["mode"] == "full"}
    actual = Counter()
    assert len(rows) == len({(r["uid"], r["stmt"]) for r in rows})
    for r in rows:
        u, k = r["uid"], r["request"]
        offer = requests[u, "full"][k]
        assert r["stmt"] in offer["sites"] and not offer["seen"]
        assert ev.opaque(k, [r["target"]]) == offer["members"]
        info = r["before"]
        assert info == r["after"] and info["native"] and info["raw"] and not info["owner"]
        assert digest([info["host"], *info["span"]]) == offer["span"]
        assert groups[u]["outcomes"][4]["score"] == r["score"]
        assert type(r["n"]) is int and r["n"] >= 1
        actual[u] += r["n"]
    for uid, g in groups.items():
        a, b = g["outcomes"][3:5]
        assert actual[uid] == b["directed_admitted"] == b["admitted"] - a["admitted"]
    return (
        actual.total(),
        len(rows),
        len({(r["uid"], r["before"]["host"], r["target"]) for r in rows}),
        sum(r["before"]["export"] for r in rows),
    )


if __name__ == "__main__":
    if not __debug__ or not (
        len(sys.argv) == 1 or (len(sys.argv) == 3 and sys.argv[1] == "--build")
    ):
        raise ValueError("Use no arguments or --build STAGING")
    if len(sys.argv) == 3:
        rows = list(collect(Path(sys.argv[2])))
        validate(rows)
        use(FILE, rows)
    print("C events, sites, pairs, previous exact exports at same line", validate(read(FILE)))
