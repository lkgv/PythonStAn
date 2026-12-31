"""Witness an actual transfer and contrast a deterministic exhaustive control."""
from __future__ import annotations

import json
import sys

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_native_support import bridge, lines, signed, support_counts
from scripts.v31.fp_pairs import check_plans, read
from scripts.v31.native import ROOT, canonical, truth_for, write
from scripts.v31.native_report import valid

OUTPUT = ROOT / "artifacts/v31/public/callable_evidence.json"
PRIMARY = ("P0", "L")


def matched(base, candidate, mode):
    assert base.keys() >= candidate.keys()
    for arm, record in candidate.items():
        assert record.get("invocation_study", "original") == mode
        for key in ("uid", "source_sha256", "roles_sha256", "queries_sha256", "selection_sha256"):
            assert record[key] == base[arm][key], (mode, arm, key)
        assert record["settled"] and not record["exhausted"]
        assert record["dispatch"]["omitted"] == 0
    if len(candidate) == 2:
        check_plans(candidate)


def classify(record, truth):
    checks = []
    for family, stmt, u, v, n, ok in record["dispatch"]["supported"]:
        pair = canonical(u), canonical(v)
        checks.append(dict(family=family, stmt=stmt, caller=pair[0], callee=pair[1],
                           line=n, exported=ok, production=valid("Production", pair),
                           witnessed=pair in truth))
    assert len(checks) == len({r["stmt"] for r in checks})
    return sorted(checks, key=lambda r: r["stmt"])


def score(uid, original, requested, exhaustive):
    truth = truth_for(uid)[0]
    records, cohorts = {}, {}
    for tag, group in (("original", original), ("requested", requested), ("exhaustive", exhaustive)):
        matched(original, group, tag)
        for arm, row in group.items():
            key = tag + "/" + arm
            cohorts[key] = row
            links = classify(row, truth)
            assert all(r["exported"] for r in links)
            records[key] = dict(
                checks=links, owned=row["dispatch"]["owned"], missed=row["dispatch"]["omitted"],
                steps=row["local_budget"]["visited"], supported_frames=row["frames"],
                source=row["source_sha256"],
                commitments={k: row[k + "_sha256"] for k in ("roles", "queries", "selection")},
                graphs={k: digest(row[k]) for k in ("edges", "raw")}, views={},
            )
    for view in ("All", "Production"):
        actual = {p for p in truth if valid(view, p)}
        views = {k: bridge(r, view) for k, r in cohorts.items()}
        for k, g in views.items():
            baseline = views["original/" + cohorts[k]["arm"]]
            records[k]["views"][view] = dict(
                observed=len(actual), counts=support_counts(g, actual), delta=signed(baseline, g, actual),
                new=sorted((g["exported"] - baseline["exported"]) & actual),
                lost=sorted((baseline["exported"] - g["exported"]) & actual),
                new_joint=sorted((g["joint"] - baseline["joint"]) & actual),
                lost_joint=sorted((baseline["joint"] - g["joint"]) & actual),
            )
    return records


def witness(folder="invocation_p72"):
    path = WORK / "matrix" / "full"
    uid = 28
    return score(uid, read(path, uid, PRIMARY),
                 read(WORK / (folder + "_requested") / "full", uid, PRIMARY),
                 read(WORK / (folder + "_exhaustive") / "full", uid, ("P0",)))


def verify(records):
    assert len(records) == 5 and len({v["source"] for v in records.values()}) == 1
    for k, row in records.items():
        old = records["original/" + k.split("/")[1]]
        assert old["commitments"] == row["commitments"]
        assert row["steps"] == old["steps"] == 200
        assert row["missed"] == 0
        assert len(row["checks"]) == sum(row["owned"].values())
        assert all(r["exported"] for r in row["checks"])
        for view, rec in row["views"].items():
            orig = old["views"][view]["counts"]
            for name, v in rec["counts"].items():
                d = rec["delta"][name]
                assert v["hits"] == d["common"] + d["gain"]
                assert orig[name]["hits"] == d["common"] + d["loss"]
                assert v["pairs"] - v["hits"] == orig[name]["pairs"] - orig[name]["hits"] + d["extra"] - d["removed"]
            for key, gain, loss in (("exported", "new", "lost"), ("joint", "new_joint", "lost_joint")):
                assert len(rec[gain]) == rec["delta"][key]["gain"]
                assert len(rec[loss]) == rec["delta"][key]["loss"]
    def fields(k):
        return {(r["stmt"], r["caller"], r["callee"], r["line"]) for r in records[k]["checks"]
                if "FieldInvocation" in r["family"] and r["production"] and r["witnessed"]}
    assert len(fields("requested/L")) == 1
    assert fields("requested/L") == fields("exhaustive/P0")
    assert not fields("requested/P0")
    assert records["requested/P0"]["graphs"]["edges"] == records["exhaustive/P0"]["graphs"]["edges"]


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Enable assertions. Use --build only on the original work area.")
    rows = witness() if sys.argv[1:] else json.loads(OUTPUT.read_text())
    verify(rows)
    if sys.argv[1:]:
        write(OUTPUT, rows)
    for k, record in rows.items():
        print(k, len(record["checks"]), *(tuple(r["counts"][label]["hits"]
              for label in ("exported", "exact", "joint")) for r in record["views"].values()))
