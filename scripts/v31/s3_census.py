"""Public cross-check of disjoint evidence streams. Never import this from a solver."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import sys

from scripts.v31.fp_body_tables import emit
from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_archive import REFERENCE, archived
from scripts.v31.s3_dependencies import FILE as OBS
from scripts.v31.s3_panel import locked, raw
from scripts.v31.s3_sources import PANEL, pins

FILE = PUB / "scale3_census.json"


def failed(path):
    records = set()
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith(("FAILED ", "ERROR ")) and "::" in line:
            key = line.split(" ", 1)[1].split(" - ", 1)[0]
            records.add(key)
    return sorted(records)


def acquire(base, uid):
    project = raw(base, uid)
    b = json.loads((base / "base" / f"{uid}.json").read_bytes())
    traces = json.loads((base / "truth" / f"{uid}.json").read_bytes())
    summary = traces.pop("summary")
    assert summary["per_field"] == {k: digest(v) for k, v in traces.items()}
    assert summary["source"] == digest(project["files"])
    assert b["source_sha256"] == digest(locked(uid)) and b["uid"] == uid
    assert b["arm"] == "B" and not b["exhausted"] and b["settled"]
    assert not b["accepted"] and not traces["panel"]
    prefix = "g" if uid == 40 else "d"
    _health(base, prefix, uid, summary)
    for c in summary["captures"]:
        path = base / f"{prefix}-{uid}-{c['kind']}"
        assert sha256((path / "observations.json").read_bytes()).hexdigest() == c["digest"]
        c["failed_tests"] = failed(path.with_suffix(".log"))
    initial = {k: b[k] for k in ("source_sha256", "scopes", "statements", "solver_s", "cpu_s")}
    initial.update(edges=len(b["edges"]), digest=digest(b))
    return dict(summary, initial=initial)


def _health(base, prefix, uid, summary):
    for c in summary["captures"]:
        src = base / f"{prefix}-{uid}-{c['kind']}" / "observations.json"
        data = json.loads(src.read_bytes())
        keys = data["links"].keys() - set(data.get("excluded", ()))
        keys -= {k for _, status, k in data["extras"] if status != "passed"}
        assert c["passing"] == len(keys)
        c["type_cases"] = sum(bool(data["links"][k][0]) for k in keys)
        c["edge_cases"] = sum(bool(data["links"][k][1]) for k in keys)
        c["health"] = data.get("health", {})


def join_counts(counts, passing):
    assert counts["monitor"] + counts["profile"] == counts["either"] + counts["common"]
    assert counts["matched"] + counts["crossed_only"] == counts["common"]
    assert 0 <= counts["identical"] <= passing
    assert 0 < counts["matched"] <= counts["membership"] <= passing * counts["matched"]


def check(r, observer):
    uid = r["uid"]
    assert uid == observer["uid"] and r["pin"] == pins()[uid]["commit"]
    assert r["dynapyt"] == archived(uid) and r["snapshot"]["reference"] == REFERENCE
    assert r["snapshot"]["pairs_sha256"] == r["per_field"]["archive"]
    assert r["snapshot"]["pairs"] <= r["snapshot"]["raw_function"]
    assert r["snapshot"]["snapshot_files"] <= r["files"]
    assert r["py_lines"] > 0 and r["initial"]["statements"] > r["initial"]["scopes"] > 0
    check_observers(r, observer)
    check_views(r)
    for c in r["captures"]:
        check_health(uid, c)


def check_health(uid, c):
    assert 0 < c["edge_cases"] <= c["type_cases"] <= c["passing"]
    if uid == 40:
        h = c["health"]
        outcomes = sum(n for key, n in c["outcomes"].items() if key.startswith("call."))
        assert h["checks"]["exit"] == outcomes
        assert h["checks"]["enter"] == outcomes
        assert c["type_cases"] <= h["type_cases"]
        assert c["edge_cases"] <= h["edge_cases"]


def check_observers(r, observer):
    assert [c["kind"] for c in r["captures"]] == ["monitor", "profile"]
    assert len({c["revision"] for c in r["captures"]}) == 1
    first, second = r["captures"]
    assert first["argv"] == second["argv"] and first["pytest"] == second["pytest"]
    for c in r["captures"]:
        assert c["revision"].startswith("3.12.") and c["argv"][-1] == observer["suite"]
        assert 0 < r["passing"] <= c["passing"] <= c["outcomes"]["call.passed"]
        if c["passing"] == r["passing"]:
            assert c["names"] == r["passed"]


def check_views(r):
    join_counts(r["links"], r["passing"])
    join_counts(r["labels"], r["passing"])
    a, p = (r["views"][name] for name in ("All", "Production"))
    assert all(0 <= p[k] <= a[k] for k in p)
    assert a["expressions"] == r["exact"]["unique"] and a["callsites"] == r["exact"]["sites"]
    assert a["expressions"] <= r["exact"]["call_span"] <= r["links"]["matched"]
    assert a["pairs"] <= r["links"]["matched"]
    assert a["returns"] <= a["coordinates"] <= a["points"] <= r["labels"]["matched"]


def rows(records, subset=PANEL):
    assert tuple(r["uid"] for r in records) == subset
    observers = {row["uid"]: row for row in json.loads(OBS.read_bytes())}
    for r in records:
        check(r, observers[r["uid"]])
        b = r["initial"]
        for view in ("All", "Production"):
            yield dict(uid=r["uid"], project=r["dynapyt"]["name"], pin=r["pin"], view=view,
                       input_lines=r["py_lines"], input_files=r["files"], initial_ir=b["statements"],
                       initial_cpu_s=b["cpu_s"], initial_wall_s=b["solver_s"], passing=r["passing"],
                       dynapyt_all=r["dynapyt"]["pairs"], dynapyt_exact_all=r["dynapyt"]["exact"],
                       snapshot_all=r["snapshot"]["pairs"], **r["views"][view])


def cases(records):
    for r in records:
        for c in r["captures"]:
            out = c["outcomes"]
            yield dict(uid=r["uid"], kind=c["kind"], target=c["argv"][-1], collected=c["collected"],
                       status=c["status"], passed=c["passing"], call_passed=out["call.passed"],
                       call_failed=out.get("call.failed", 0), call_skipped=out.get("call.skipped", 0),
                       setup_failed=out.get("setup.failed", 0), setup_skipped=out.get("setup.skipped", 0),
                       teardown_failed=out.get("teardown.failed", 0), subpasses=c["subtests"].get("passed", 0),
                       type_cases=c["type_cases"], edge_cases=c["edge_cases"], cpu=c["cpu"],
                       interrupted=len(c["health"].get("interrupted", [])), common_passes=r["passing"], common_events=r["links"]["matched"],
                       common_labels=r["labels"]["matched"], tests_sha256=c["names"], capture_sha256=c["digest"])


def main():
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use optional STAGING to build, otherwise validate")
    build = len(sys.argv) == 2
    if build:
        records = [acquire(Path(sys.argv[1]), uid) for uid in PANEL]
        assert len(list(rows(records))) == 2 * len(PANEL)
        write(FILE, records)
    records = json.loads(FILE.read_bytes())
    emit("scale_census", rows(records), build)
    emit("scale_cases", cases(records), build)


if __name__ == "__main__":
    main()
