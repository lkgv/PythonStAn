"""Audit the pre-seed opportunity set without observations or execution labels."""
from __future__ import annotations

import ast
import csv
import io
import json
import sys
from collections import Counter
from itertools import product

from scripts.v31.fp_domain import digest
from scripts.v31.native import DEV, write
from scripts.v31.native_report import PUB

SITE = PUB / "nomination_sites.json"
SUMMARY = PUB / "nomination_counts.csv"
MODES = ("full", "library")
ARMS = ("P0", "L")


def operands(v):
    if v is None:
        return None
    # Allocation numbers are a screening condition only. There is no proof here.
    exact = v["exact"]
    concrete = sum(k == "INSTANCE" and type(site) is int and site >= 0 for _, k, _, site, _ in exact)
    return dict(atoms=len(exact), heuristic=len(v["heuristic"]), ports=v["ports"],
                located=concrete, classes=sum(t[1] == "CLASS" for t in exact))


def projection(row):
    chain = row["operands"]
    return dict(site=row["site"], signed=row["signed"], frames=row["frames"],
                raw=len(row["raw"]), target=operands(row["target"]),
                shape=[o.get("kind") for o in chain], path=[operands(t["value"]) for t in chain],
                hash=digest(row))


def unmatched(root, key):
    """Tag a source construct. Do not invent a statement identifier for it."""
    name, *coords = key
    for path in root.rglob("*.py"):
        module = ".".join(path.relative_to(root).with_suffix("").parts).removeprefix("src.")
        if not name.startswith(module + "."):
            continue
        for obj in ast.walk(ast.parse(path.read_bytes())):
            if not isinstance(obj, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp)):
                continue
            for v in ast.walk(obj):
                if isinstance(v, ast.Call) and [v.lineno, v.col_offset, v.end_lineno, v.end_col_offset] == coords:
                    return type(obj).__name__
    return "unresolved"


def probe(mode, uid):
    from scripts.v31.fp_directory import MASK
    from scripts.v31.fp_nomination_inputs import DEST
    raw = {a: json.loads((DEST / mode / a / f"{uid}.json").read_text()) for a in ARMS}
    assert all((r["mode"], r["uid"], r["arm"]) == (mode, uid, a) for a, r in raw.items())
    assert raw["P0"]["source"] == raw["L"]["source"]
    answers, results = {}, {}
    for a, r in raw.items():
        answers[a] = {tuple(k): v for k, v in r["offers"]}
        results[a] = {tuple(o["key"]): projection(o) for o in r["rows"]}
        assert len(answers[a]) == len(r["offers"]) and len(results[a]) == len(r["rows"])
        assert results[a].keys() <= answers[a].keys()
    assert answers["P0"].keys() == answers["L"].keys()
    assert results["P0"].keys() == results["L"].keys()
    sites = []
    for k in sorted(answers["P0"]):
        matched = k in results["L"]
        gap = None if matched else unmatched(MASK / str(uid), k)
        record = {a: dict(choice=answers[a][k], state=results[a].get(k)) for a in ARMS}
        sites.append(dict(key=k, gap=gap, **record))
    return dict(uid=uid, mode=mode, source=raw["P0"]["source"], inputs={a: digest(v) for a, v in raw.items()},
                sites=sites)


def check_panel(panel):
    assert [(r["mode"], r["uid"]) for r in panel] == list(product(MODES, DEV))
    for p in panel:
        keys = [tuple(k["key"]) for k in p["sites"]]
        assert keys == sorted(set(keys)) and all(len(t) == 5 for t in keys)
        for r in p["sites"]:
            _check_site(r)
            if not r["gap"]:
                assert r["P0"]["state"]["site"] == r["L"]["state"]["site"]


def _check_site(r):
    for a in ARMS:
        x = r[a]["state"]
        assert len(r[a]["choice"]) <= (1 if a == "P0" else 3)
        assert (x is None) == bool(r["gap"])
        if x is not None:
            assert len(x["frames"]) == 3 and x["shape"] and len(x["shape"]) == len(x["path"])
            assert x["site"] >= 0 and x["signed"] in (False, True)


def counters(r, arm):
    x = r[arm]["state"]
    choice = r[arm]["choice"]
    mismatch = set(c[0] for c in choice) != set(c[0] for c in r["P0"]["choice"])
    values = dict(sites=1, selected=bool(choice), symbols=len(choice), multiple=len(choice) > 1,
                  compared_to_static=mismatch, absent=x is None)
    if not x:
        return values
    return _observed(values, x, choice, mismatch)


def _observed(values, x, choice, mismatch):
    frame, spec, clean = x["frames"]
    target = x["target"] or {}
    path = x["path"]
    base = (path[1] or {}) if len(path) > 1 else {}
    deep = x["shape"][:2] == ["IRLoadAttr", "IRLoadAttr"]
    values.update(located=1, signed=x["signed"], cloned=frame, mixed=spec and clean,
                  any_raw=x["raw"] > 0, any_exact=bool(target.get("atoms")), open=bool(target.get("ports")),
                  instance_site=bool(base.get("located")), double_read=deep, different=bool(choice) and mismatch,
                  changed_address=bool(choice and mismatch and base.get("located")),
                  changed_chain=bool(choice and mismatch and deep))
    return values


def totals(panel):
    for p in panel:
        for a in ARMS:
            values = Counter()
            for r in p["sites"]:
                values.update(counters(r, a))
            assert values["sites"] == values["absent"] + values["located"]
            yield dict(uid=p["uid"], mode=p["mode"], arm=a, **values)


def table(build=False):
    if build:
        write(SITE, [probe(mode, uid) for mode, uid in product(MODES, DEV)])
    panel = json.loads(SITE.read_text())
    check_panel(panel)
    rows = list(totals(panel))
    stream = io.StringIO()
    writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    if build:
        SUMMARY.write_text(stream.getvalue())
    assert SUMMARY.read_text() == stream.getvalue()
    print(len(rows), sum(r["sites"] for r in rows), digest(panel))
    return rows


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build only for private operands")
    table(bool(sys.argv[1:]))
