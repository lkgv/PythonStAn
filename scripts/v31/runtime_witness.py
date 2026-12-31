"""Convert observations to the original lexical coordinates, without prediction access."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from scripts.v31.native import canonical, is_test
from scripts.v31.native_report import fingerprint

from pythonstan.clients_and_eval.dynamic_truth_tracer import _lexical_scope

BACKENDS = ("profile", "monitor")
PHASES = ("passed", "all")
MODES = (*BACKENDS, "both", "either")
VIEWS = ("Production", "All")


def read_capture(path: Path, uid: int, kind: str):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 100_000_000:
        raise ValueError("Expected regular observation file")
    row = json.loads(path.read_text())
    assert row["kind"] == kind and row["uid"] == uid and row["status"] in (0, 1)
    check_outcomes(row)
    assert row["types"]["passed"] and row["edges"]["passed"]
    return row


def check_outcomes(row):
    out = row["outcomes"]
    assert out["call.passed"] > 0
    assert sum(v for k, v in out.items() if k.startswith("setup.")) == row["collected"]
    assert sum(v for k, v in out.items() if k.startswith("call.")) == out["setup.passed"]
    assert Counter(phase + "." + status for phase, status, _ in row["extras"]) == {
        k: v for k, v in out.items() if not k.endswith(".passed")
    }
    assert all(len(h) == 64 and int(h, 16) >= 0 for _, _, h in row["extras"])
    assert bool(row["status"]) == any(k.endswith(".failed") for k in out)


def rows(data, table, phase):
    if phase not in PHASES:
        raise ValueError("Invalid phase")
    for result, items in data[table].items():
        assert result in ("passed", "failed", "skipped")
        if phase == "all" or result == "passed":
            yield from items


def labels(data, phase):
    result = set()
    for mod, scope, line, var, typ, action in rows(data, "types", phase):
        assert line >= 1 and action in ("start", "return", "suspend")
        assert (var == "<return>" and action == "return") or var.isidentifier()
        assert mod and typ and isinstance(typ, str)
        result.add((mod, _lexical_scope(scope), var, typ))
    return result


def calls(data, phase):
    return {
        (canonical(_lexical_scope(src)), canonical(_lexical_scope(dst)))
        for src, line, dst in rows(data, "edges", phase)
        if line > 0
    }


def merge(a, b):
    return dict(profile=a, monitor=b, both=a & b, either=a | b)


def subset(view, values, pair=False):
    if view == "All":
        return set(values)
    assert view == "Production"
    return {row for row in values if not any(is_test(s) for s in row[: (2 if pair else 1)])}


def by_site(points):
    sites = defaultdict(set)
    for m, s, v, t in points:
        sites[m, s, v].add(t)
    return {k: frozenset(v) for k, v in sorted(sites.items())}


def site_labels(records):
    return {(*key, t) for key, types in records.items() for t in types}


def summary(row):
    meta = {k: v for k, v in row.items() if k not in ("types", "edges", "hierarchy")}
    return dict(
        **meta,
        digest=fingerprint(row),
        events={k: len(val) for k, val in row["types"].items()},
        call_lines={k: len(val) for k, val in row["edges"].items()},
        classes=len(row["hierarchy"]),
    )


def conditions(uid, captures, old_calls, old_sites):
    for phase in PHASES:
        values = merge(*(labels(x, phase) for x in captures))
        edges = merge(*(calls(x, phase) for x in captures))
        for view in VIEWS:
            prior = subset(view, old_calls, True)
            prev = subset(view, site_labels(old_sites))
            for mode in MODES:
                pts = subset(view, values[mode])
                pairs = subset(view, edges[mode], True)
                table = by_site(pts)
                row = dict(
                    uid=uid,
                    phase=phase,
                    view=view,
                    source=mode,
                    labels=len(pts),
                    sites=len(table),
                    returns=sum(k[2] == "<return>" for k in table),
                    old_labels=len(prev),
                    shared_labels=len(pts & prev),
                    pairs=len(pairs),
                    old_pairs=len(prior),
                    shared_pairs=len(pairs & prior),
                    label_sha=fingerprint(sorted(pts)),
                    pair_sha=fingerprint(sorted(pairs)),
                )
                yield row, table


def captures_for(folder, uid):
    data = [read_capture(folder / f"{uid}-{k}" / "observations.json", uid, k) for k in BACKENDS]
    for k in ("revision", "pytest", "uid", "collected"):
        assert data[0][k] == data[1][k]
    return data
