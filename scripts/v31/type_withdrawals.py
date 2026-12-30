"""Reconcile same-state type boundary changes and all observed counterexamples by site.

No audit of dynamic state is possible on the three projects with call edges alone.
Only normalized locations, change evidence and contradicted types are published.
"""

from __future__ import annotations

import json
import sys
from collections import Counter

from scripts.v31.check_public import load
from scripts.v31.native import ART, DEV, NAMES, is_test, truth_for, write
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.publication_checks import populations, report
from scripts.v31.replay_safety import safety

ARMS = ("B", "H", "AO2", "U")
PILOT = (15, 17, 28)
RECEIPTS = PUB / "type_withdrawals.json"
SUMMARY = PUB / "type_guard_summary.csv"
FAILURES = PUB / "type_counterexamples.csv"


def extract(uid, arm):
    row = json.loads((ART / f"stage3/typecheck0/{arm}/{uid}.json").read_text())
    assert (row["project"], row["arm"], row["uid"]) == (NAMES[uid], arm, uid)
    before = row["before"]
    after = row["after"]
    assert not after["closed_failures"]
    s = report(row)
    evidence = before["inclusion"]
    assert after["inclusion"]["mean_type_width"] == evidence["mean_type_width"]
    assert (uid in PILOT) == bool(evidence["total_sites"])
    assert all(not x["site"][2].startswith(("self.", "cls.")) for x in row["changes"])
    _, truth = truth_for(uid)
    changes = [dict(r, observed=bool(truth.get(tuple(r["site"])))) for r in row["changes"]]
    bad = [{k: r[k] for k in ("site", "closed_pred", "missed")} for r in before["closed_failures"]]
    return dict(
        uid=uid,
        project=row["project"],
        arm=arm,
        measure=s,
        views=list(populations(row)),
        withdrawals=changes,
        failures=bad,
    )


def audit_sites(data):
    m = data["measure"]
    changes = data["withdrawals"]
    index = {tuple(r["site"]): r for r in changes}
    assert len(changes) == len(index)
    assert all(r["heuristic"] or r["formal"] for r in changes)
    assert all(not r["ports"] for r in changes)
    assert all(not r["heuristic"] or r["heuristic_atoms"] for r in changes)
    assert sum(r["observed"] for r in changes) == m["closed_before"] - m["closed_after"]
    if data["uid"] not in PILOT:
        assert not m["exit_checks"] and not m["checked"]
    assert m["missed_after"] == m["exit_flags"] == 0
    assert m["missed_before"] == len(data["failures"])
    for row in data["failures"]:
        assert index[tuple(row["site"])]["observed"]
        assert row["missed"] and row["closed_pred"]
        assert set(row["missed"]).isdisjoint(row["closed_pred"])


def audit_views(x):
    for row in x["views"]:
        group = [r for r in x["withdrawals"] if row["view"] == "All" or not is_test(r["site"][0])]
        reasons = Counter((r["heuristic"], r["formal"]) for r in group)
        assert row["heuristic_only"] == reasons[True, False]
        assert row["open_callers_only"] == reasons[False, True]
        assert row["both"] == reasons[True, True]
        assert row["typed"] >= row["old_closed"] >= row["guarded_closed"]
        assert row["old_closed"] - row["guarded_closed"] == len(group)


def cases(x):
    by_key = {tuple(r["site"]): r for r in x["withdrawals"]}
    for failure in x["failures"]:
        site = tuple(failure["site"])
        info = by_key[site]
        yield dict(
            project=x["project"],
            arm=x["arm"],
            module=site[0],
            scope=site[1],
            variable=site[2],
            production=int(not is_test(site[0])),
            prior_prediction="|".join(failure["closed_pred"]),
            missed="|".join(failure["missed"]),
            heuristic=int(info["heuristic"]),
            open_callers=int(info["formal"]),
            original_ports=info["ports"],
            guarded_status="open",
        )


def applicable(group, view):
    changed = [
        item
        for x in group
        for item in x["withdrawals"]
        if view == "All" or not is_test(item["site"][0])
    ]
    failures = [c for x in group for c in cases(x) if view == "All" or c["production"]]
    return changed, failures


def totals(group, arm):
    for view in ("Production", "All"):
        rows = [row for x in group for row in x["views"] if row["view"] == view]
        counts = Counter()
        for r in rows:
            counts.update({k: v for k, v in r.items() if k not in ("arm", "project", "view")})
        withdrawn = counts["old_closed"] - counts["guarded_closed"]
        changed, failures = applicable(group, view)
        assert withdrawn == len(changed)
        yield dict(
            arm=arm,
            view=view,
            projects=len(rows),
            **counts,
            withdrawn=withdrawn,
            observed_withdrawals=sum(x["observed"] for x in changed),
            contradictions=len(failures),
        )


def verify_table(rows, filename):
    found = load(filename)
    normalize = [{k: str(v) for k, v in row.items()} for row in rows]
    assert found == normalize


def coverage(rows):
    assert [(x["uid"], x["arm"]) for x in rows] == [(u, a) for u in DEV for a in ARMS]
    for x in rows:
        assert x["project"] == NAMES[x["uid"]]
        assert [r["view"] for r in x["views"]] == ["Production", "All"]
        assert all(
            (r["project"], r["arm"]) == (x["project"], x["arm"])
            for r in [*x["views"], x["measure"]]
        )
        audit_sites(x)
        audit_views(x)


def matched_safety(rows):
    index = {(r["uid"], r["arm"]): r for r in rows}
    for uid in DEV:
        for key in ("failures", "withdrawals"):
            left, right = (index[uid, arm][key] for arm in ("H", "AO2"))
            assert sorted(left, key=lambda r: r["site"]) == sorted(right, key=lambda r: r["site"])
    print("H and AO2 have identical withdrawal locations, causes and counterexamples")


def validate(rows, record):
    coverage(rows)
    matched_safety(rows)
    verify_table([x["measure"] for x in rows], "inclusion_dev6.csv")
    verify_table([r for x in rows for r in x["views"]], "types_dev6.csv")
    safety("dev6")
    summary = [r for arm in ARMS for r in totals([x for x in rows if x["arm"] == arm], arm)]
    failures = [c for x in rows for c in cases(x)]
    verify_file(SUMMARY, summary, record)
    verify_file(FAILURES, failures, record)
    for r in summary:
        print(
            r["arm"],
            r["view"],
            r["old_closed"],
            r["guarded_closed"],
            "withdrawn",
            r["withdrawn"],
            "observed",
            r["observed_withdrawals"],
            "contradicted",
            r["contradictions"],
        )


def run(record=False):
    if record:
        write(RECEIPTS, [extract(uid, a) for uid in DEV for a in ARMS])
    validate(json.loads(RECEIPTS.read_text()), record)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions, optional record")
    run(bool(sys.argv[1:]))
