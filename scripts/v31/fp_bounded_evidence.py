"""Separate proposal, proof and recovery counts for the finite receiver experiment."""
from __future__ import annotations

from collections import Counter
import json
import sys

from scripts.v31.fp_body_panel import MAIN, pairs, table
from scripts.v31.fp_body_tables import emit
from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro_interventions import ROOT
from scripts.v31.native import write
from scripts.v31.native_report import PUB

FILE = PUB / "finite_method.json"


def capture(name, case, arm, group, entry):
    uid = case["uid"]
    stage = "display" if group == "display" else "original"
    r = json.loads((ROOT/name/stage/arm/(uid + ".json")).read_bytes())
    assert r["recipe"] == name and r["source_sha256"] == case["source"]
    assert r["arm"] == arm and digest(r["raw"]) == entry["raw"]
    phases = r["finite_phases"]
    first, last = phases[0], phases[-1]
    directions = r["finite_directions"]
    assert digest(directions) == r["finite_hash"]
    assert r["finite_scan"] == (name == "scan")
    supported = [v for v in r["dispatch"]["supported"] if v[0].endswith("FiniteMethod")]
    return dict(uid=uid, arm=arm, group=group, name=name, directions=directions,
                complete=first["completed"], steps=first["steps"], offers=first["offers"],
                candidates=first["owners"], retained=last["owners"],
                bindings=supported, phases=len(phases), snapshot=digest(phases))


def build():
    records = []
    for name in ("bounded", "scan"):
        for case in table(name):
            for group in ("arms", "display"):
                for arm, receipt in sorted(case[group].items()):
                    if arm not in ("B", "U"):
                        records.append(capture(name, case, arm, group, receipt))
    return records


def validate(r, after):
    scan = r["name"] == "scan"
    assert r["steps"] >= 0 and r["offers"] >= 0 and r["phases"]
    assert not scan or not r["directions"]
    validate_links(r, after)
    for site, target, family, observe, opened, versioned, size in r["retained"]:
        assert family == ("Enumerated" if scan else "Requested") + "FiniteMethod"
        assert size > 0 and isinstance(opened, bool) and isinstance(observe, bool)
        if not scan:
            assert any(target in members for _, _, members in r["directions"])


def validate_links(r, after):
    allowed = {(site, name) for site, name, *_ in r["retained"]}
    for family, site, caller, callee, line, published in r["bindings"]:
        assert family.endswith("FiniteMethod") and (site, callee) in allowed
        if published:
            assert (caller, callee) in after


def numbers(r, before, after, gold):
    validate(r, after)
    tied = {(v[2], v[3]) for v in r["bindings"] if v[-1]}
    complete = r["complete"]
    return Counter(cases=1, complete=complete, queries=len(r["directions"]), steps=r["steps"],
                   offers=r["offers"], first=len(r["candidates"]), retained=len(r["retained"]),
                   observed_only=sum(v[3] for v in r["retained"]),
                   open_kept=sum(v[4] for v in r["retained"]), links=len(r["bindings"]),
                   joint=len(tied), duplicate=len(tied & before), verified=len(tied & gold),
                   new_joint=len(tied & gold - before), unmatched=len(tied - gold),
                   gained=len((after-before) & gold), lost=len((before-after) & gold))


def check(data):
    index = {(r["name"], r["uid"], r["arm"], r["group"]): r for r in data}
    assert len(index) == len(data) == 2*(1496-320)
    control = table("unified")
    for name in ("bounded", "scan"):
        trial = table(name)
        for arm in MAIN[2:]:
            for view in (("locked", "decoder") if arm in ("L", "CL", "-A", "-V") else ("locked",)):
                total = Counter()
                for x, y in zip(control, trial, strict=True):
                    uid = x["uid"]
                    assert y["uid"] == uid and x["truth"] == y["truth"]
                    group = "display" if view == "decoder" and arm in x["display"] else "arms"
                    r = index[name, uid, arm, group]
                    a, b = (pairs(z[group][arm]["graph"]["joint"]) for z in (x, y))
                    total.update(numbers(r, a, b, pairs(x["truth"])))
                assert total["cases"] == 160
                yield dict(rule=name, arm=arm, policy=view, **total)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build or no arguments")
    record = bool(sys.argv[1:])
    if record:
        write(FILE, build())
    emit("finite", check(json.loads(FILE.read_bytes())), record)
