"""Reconcile signed operands, untrusted choices and a single import-resolution receipt."""
from __future__ import annotations

from collections import Counter
import csv
import io
import json
import sys

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_nominations import SITE, check_panel
from scripts.v31.fp_pairs import check
from scripts.v31.native import write

CHOICE = SITE.with_name("nomination_agreement.csv")
IMPORT = SITE.with_name("package_preflight.json")


def decision(r):
    static, model = ({c[0] for c in r[a]["choice"]} for a in ("P0", "L"))
    if static == model:
        return "same" if static else "neither"
    if not model:
        return "skip"
    if not static:
        return "new"
    return "expand" if static < model else "replace"


def summarize(data):
    for project in data:
        sites = project["sites"]
        stats = Counter(decision(r) for r in sites)
        counts = {k: stats[k] for k in ["same", "neither", "skip", "new", "expand", "replace"]}
        assert sum(counts.values()) == len(sites)
        stats_gap = Counter(decision(r) for r in sites if r["gap"])
        assert not set(stats_gap) - {"replace", "skip"}
        yield dict(uid=project["uid"], mode=project["mode"], sites=len(sites),
                   **counts, gap_replace=stats_gap["replace"], gap_skip=stats_gap["skip"])


def preflight():
    row = json.loads((WORK / "export_package/full/L/41.json").read_text())
    check(row)
    p = row["projection"]
    names = set(p["uses"])
    x = {k: row[k] for k in ("uid", "arm", "source_sha256", "selection_sha256",
         "queries_sha256", "roles_sha256", "claims_sha256", "intervention", "settled",
         "cpu_ns", "exhausted", "solver_s")}
    for field in ("raw", "edges"):
        x[field] = [e for e in row[field] if e[1] in names and e[3] == "Exact"]
    return dict(x, claims=p["claims"], uses=p["uses"], owned=row["dispatch"]["owned"],
                linked=row["dispatch"]["supported"], receipt=digest(row))


def _coordinates(r, count):
    raw = {tuple(e) for e in r["raw"]}
    assert raw == {tuple(e) for e in r["edges"]}
    assert all(e[1] in r["uses"] and e[3] == "Exact" and e[2] > 0 for e in raw)
    callers = {(e[0], e[1]) for e in raw}
    assert 0 < len(callers) <= len(raw) <= count
    return raw, callers


def validate(r):
    assert r["uid"] == 41 and r["arm"] == "L" and r["intervention"] == "package"
    assert r["settled"] and not r["exhausted"] and not r["linked"]
    assert digest(r["claims"]) == r["claims_sha256"]
    assert all(int(k) >= 0 and n == 2 and opened is True and name in r["uses"]
               for k, (name, n, opened) in r["claims"].items())
    count = len(r["claims"])
    assert count == r["owned"]["PackageClass"] == sum(r["uses"].values())
    raw, callers = _coordinates(r, count)
    print("package", count, len(raw), len(callers), digest(r))


def main(record=False):
    data = json.loads(SITE.read_text())
    check_panel(data)
    rows = list(summarize(data))
    stream = io.StringIO()
    writer = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    if record:
        CHOICE.write_text(stream.getvalue())
        write(IMPORT, preflight())
    assert CHOICE.read_text() == stream.getvalue()
    validate(json.loads(IMPORT.read_text()))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build for private source operands")
    main(bool(sys.argv[1:]))
