"""Compare positive invocation supplements to their own ordinary native graphs."""
from __future__ import annotations

import json
import sys
from collections import Counter

from scripts.v31.fp_body_panel import MAIN, REPAIRED, ROOT, RESULT, pairs, table
from scripts.v31.fp_domain import digest
from scripts.v31.descriptor_trials import normalized
from scripts.v31.native import dyn
from scripts.v31.fp_native_support import bridge, lines
from scripts.v31.fp_pairs import read
from scripts.v31.native import write

TRIAL = "entry_store"
RECEIPTS = RESULT.with_name("invocation_receipts.json")


def resolved(table, statements):
    return sorted({(a, b, n) for u, v, n in statements for a, b in normalized(table, [(u, v)])})


def supplement(raw, reference, symbols):
    assert digest(raw["raw"]) == reference["raw"]
    values = raw["projection"]["invocation"]
    assert values["types"] == digest(raw["types"])
    old = raw["projection"]["functions"]
    assert digest([raw["raw"], raw["edges"], raw["types"], old]) == reference["published"]
    assert values["refusal"] is None or not (values["witness"] or values["statement_facts"])
    exported = lines(raw["edges"], "All")
    ordinary = lines(raw["raw"], "All")
    proof = lines(values["added"], "All")
    assert proof == {(p[4], p[5], p[6]) for p in values["statement_facts"]}
    origin = bridge(raw, "All")
    for label in ("raw", "joint", "exact"):
        assert normalized(symbols, origin[label]) == pairs(reference["graph"][label])
    return dict(
        witness=values["witness"], data=values["data"], refusal=values["refusal"],
        facts=values["statement_facts"], released=sorted(proof),
        already_published=sorted(proof & exported), already_stored=sorted(proof & ordinary),
        scored=resolved(symbols, proof), scored_published=resolved(symbols, proof & exported),
        scored_stored=resolved(symbols, proof & ordinary),
        publication=reference["published"], operators=reference["calibrated"],
    )


def _stage(uid, name, data, symbols):
    typed = read(ROOT / TRIAL / name, uid, tuple(data))
    return {k: supplement(typed[k], ref, symbols) for k, ref in data.items()}


def build(before):
    rows = []
    sources = {case.case_id: case for case in dyn.discover_pydysem_cases()}
    for case in before:
        uid = case["uid"]
        with dyn.isolated_case_workspace(sources[uid]) as root:
            symbols = dyn.build_case_symbol_table(root)
            choices = _stage(uid, "display", case["display"], symbols) if case["display"] else {}
            original = _stage(uid, "original", case["arms"], symbols)
            rows.append(dict(uid=uid, arms=original, display=choices))
    return rows


def _indexed(statements):
    assert len(statements) == len(set(map(tuple, statements)))
    for host, sid, target, kind, _, _, ln, col, end, col2, known in statements:
        assert all(type(n) is int and n >= 0 for n in (host, sid, target, ln, col, end, col2))
        assert type(known) is bool and kind in {"call", "store", "load", "membership", "subscript"}
        assert ln > 0 and (ln, col) < (end, col2)


def verify_fact(record, base):
    assert record["publication"] == base["published"] and record["operators"] == base["calibrated"]
    assert bool(record["refusal"]) != bool(record["witness"])
    if record["refusal"]:
        assert not record["facts"] and not record["data"]
    statements = record["facts"]
    _indexed(statements)
    released = pairs(record["released"])
    assert released == {(t[4], t[5], t[6]) for t in statements}
    assert len(record["scored"]) <= len(released)
    for key, source in (("published", "exact"), ("stored", "raw")):
        assert pairs(record["already_"+key]) <= released
        subset = pairs(record["scored_"+key])
        assert subset <= pairs(record["scored"])
        assert {s[:2] for s in subset} <= pairs(base["graph"][source])
    assert {(p[4], p[5], p[6]) for p in statements if p[10]} <= pairs(record["already_stored"])


def verify(before, after):
    assert len(before) == len(after) == 160
    for old, r in zip(before, after, strict=True):
        assert old["uid"] == r["uid"] and set(r["arms"]) == set(MAIN)
        assert set(r["display"]) == set(old["display"])
        proof = set()
        for group in ("arms", "display"):
            for name, values in r[group].items():
                verify_fact(values, old[group][name])
                proof.add(digest([values[k] for k in ("witness", "data", "facts", "refusal", "released")]
                                 if not values["facts"] else
                                 [values["witness"], values["data"], [p[:10] for p in values["facts"]]]))
        assert len(proof) == 1, r["uid"]


def measure(before, after, arm, display=False):
    stats = Counter(cases=0, proof=0, with_statements=0, facts=0, new_statements=0,
                    raw_gain=0, exact_gain=0, joint_gain=0, ordinary_gain=0, ordinary_extras=0)
    for old, case in zip(before, after, strict=True):
        k = "display" if display and arm in case["display"] else "arms"
        v = case[k][arm]
        truth = pairs(old["truth"])
        known = old[k][arm]["graph"]
        new = {tuple(a[:2]) for a in v["scored"]}
        stats.update(cases=1, proof=int(bool(v["witness"])), with_statements=int(bool(v["facts"])),
                     facts=len(v["facts"]), new_statements=sum(not p[-1] for p in v["facts"]),
                     data_inputs=len(v["data"]), attested=len(new), observed=len(new & truth))
        for label, view in (("ordinary", "native"), ("raw", "raw"), ("exact", "exact"), ("joint", "joint")):
            base = pairs(known[view])
            combined = base | new
            stats.update({label + "_gain": len((new - base) & truth),
                          label + "_extras": len(new - base - truth),
                          label + "_tp": len(combined & truth), label + "_fp": len(combined - truth),
                          label + "_fn": len(truth - combined), label + "_perfect": int(combined == truth)})
    return dict(arm=arm, policy="decoder" if display else "locked", **stats)


def panel(record=False):
    before = table("unified")
    if record:
        rows = build(before)
        verify(before, rows)
        write(RECEIPTS, rows)
    rows = json.loads(RECEIPTS.read_text())
    verify(before, rows)
    return before, rows


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Replay with assertions. --build needs the signed solver results")
    base, results = panel(bool(sys.argv[1:]))
    for a in MAIN:
        print(measure(base, results, a))
        if a in REPAIRED:
            print(measure(base, results, a, True))
