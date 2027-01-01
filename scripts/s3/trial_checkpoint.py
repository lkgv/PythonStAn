"""Audit the interim edge report without unmasking additional projects.

The release includes per-arm counts, set commitments and within-project
symmetric differences. Final replay also re-derives them from the independent
score bundles. No archived launch counts as a fresh solve.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.s3 import bridge, trial_restart
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import UIDS, read

FILE = PUB / "scale3_edge_checkpoint.json"
MAIN = (("s6b", "NoV"), ("s6b", "-V"), ("s6b", "L"), ("s6c", "-V"), ("s6c", "L"))
COMPARISONS = ((0, 1), (1, 2), (0, 2), (3, 4), (2, 4))
VIEWS = (
    "exported_hits",
    "joint_hits",
    "exact_hits",
    "labels",
    "exported",
    "residual",
    "dead",
    "false_silences",
)
METRICS = (
    "property_writes",
    "candidates",
    "admitted",
    "directed_sites",
    "directed_admitted",
    "directed_refused",
    "property_cpu_ns",
    "contracts_cpu_ns",
    "solver_cpu_s",
)
CASE = 40


def summary(row):
    view = row["views"]["Production"]
    stats = bridge.properties(row)
    actual = sum(k[0].endswith(bridge.KINDS) for k in row["execution"]["proof"]["linked"])
    return dict(
        uid=row["uid"],
        mode=row["mode"],
        receipt=row["receipt"],
        score=digest(row),
        links=actual,
        order=row["label_order"],
        observed=digest(view["hits"]),
        **{k: stats[k] for k in METRICS},
        **{k: view["values"][k] for k in VIEWS},
    )


def moves(before, after):
    assert before["label_order"] == after["label_order"]
    result = {}
    for kind in ("exported", "joint"):
        orig, new = [set(r["views"]["Production"]["hits"][kind]) for r in (before, after)]
        result[kind] = dict(gained=sorted(new - orig), lost=sorted(orig - new))
    return result


def lost(before, after, search):
    assert before["signatures"]["queries_plan"] == after["signatures"]["queries_plan"]
    assert search["cell"] == f"{after['uid']}:full:L:200"
    checked = {
        i: why
        for stage, i, verdict, why, n in search["events"]
        if stage == "directed" and verdict == "refused"
    }
    missing = []
    previous, now = [
        set(tuple(v) for v in r["execution"]["proof"]["linked"]) for r in (before, after)
    ]
    for family, site, caller, target, line in sorted(previous - now):
        if family.startswith("Requested") and family.endswith(bridge.KINDS):
            missing.append(
                dict(site=site, line=line, caller=caller, target=target, reason=checked.get(site))
            )
    return missing


def gather(fetch, log):
    records = []
    for mode in ("full", "library"):
        for u in UIDS:
            arms = list(MAIN)
            if (mode, u) == ("full", CASE):
                arms.extend((("s6cl", "L"), ("s6cr", "L")))
            rows = [fetch(u, mode, *arm) for arm in arms]
            assert all(
                (r["uid"], r["mode"], r["label"], r["k"]) == (u, mode, a, 200)
                for r, (_, a) in zip(rows, arms, strict=True)
            )
            states = [
                dict(study=t, arm=a, **summary(r)) for r, (t, a) in zip(rows, arms, strict=True)
            ]
            deltas = [dict(before=x, after=y, **moves(rows[x], rows[y])) for x, y in COMPARISONS]
            missing = lost(rows[2], rows[4], log(u)) if mode == "full" else []
            records.append(dict(uid=u, mode=mode, outcomes=states, changes=deltas, lost=missing))
    return records


def private(home):
    def fetch(u, m, tag, arm):
        return read(home / f"{tag}_proof/{m}/{u}/{arm}_200.json")

    return gather(fetch, lambda u: read(home / f"s6c_search/{u}_full_L_200.json"))


def public():
    from scripts.s3 import sprint_records, sprint_search, trial_pairs

    stages = {
        (r["uid"], r["mode"], t, r["label"]): r
        for t in ("s6b", "s6c")
        for group in sprint_records.groups(t)
        for r in group["arms"]
    }
    for tag in ("s6cl", "s6cr"):
        (item,) = read(trial_pairs.dest(tag, CASE, "full"))["variants"]
        stages[CASE, "full", tag, "L"] = item["row"]
    logs = read(sprint_search.FILE)
    return gather(lambda *key: stages[key], lambda u: logs[f"{u}:full:L:200"])


def validate(groups):
    assert [(r["mode"], r["uid"]) for r in groups] == [
        (m, u) for m in ("full", "library") for u in UIDS
    ]
    total = Counter()
    for g in groups:
        rows = g["outcomes"]
        assert len({r["order"] for r in rows}) == 1
        assert [(r["study"], r["arm"]) for r in rows[:5]] == list(MAIN)
        if (g["mode"], g["uid"]) == ("full", CASE):
            assert len(rows) == 7 and len({r["observed"] for r in rows[4:]}) == 1
        else:
            assert len(rows) == 5
        for r in rows:
            assert r["uid"] == g["uid"] and r["mode"] == g["mode"]
            assert r["dead"] == r["residual"] == r["false_silences"] == 0
            assert r["joint_hits"] <= r["exported_hits"] <= r["exported"]
        assert len(g["changes"]) == len(COMPARISONS)
        for v, (i, j) in zip(g["changes"], COMPARISONS, strict=True):
            assert (v["before"], v["after"]) == (i, j)
            for kind, metric in (("exported", "exported_hits"), ("joint", "joint_hits")):
                p, q = [v[kind][k] for k in ("gained", "lost")]
                assert p == sorted(set(p)) and q == sorted(set(q)) and not set(p).intersection(q)
                assert len(p) - len(q) == rows[j][metric] - rows[i][metric]
                total[g["mode"], i, j, kind] += len(p) + len(q)
    for mode in ("full", "library"):
        assert total[mode, 3, 4, "exported"] == total[mode, 3, 4, "joint"] == 0
    assert total["full", 0, 2, "exported"] == 0 and total["full", 0, 2, "joint"] == 18
    assert total["full", 1, 2, "exported"] == 1 and total["full", 1, 2, "joint"] == 9
    losses = [v for r in groups for v in r["lost"]]
    assert len(losses) == 14 and len({(q["caller"], q["target"]) for q in losses}) == 9
    assert all(x["reason"] for x in losses)
    return sum(len(g["outcomes"]) for g in groups)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__:
        raise ValueError("Use assertions")
    if len(args) == 2 and args[0] == "--build":
        data = private(Path(args[1]))
        validate(data)
        use(FILE, data)
    else:
        assert args in ([], ["--public"])
    records = read(FILE)
    trial_restart.validate(read(trial_restart.FILE))
    if args == ["--public"]:
        assert records == public()
    print("Checkpoint", validate(records), digest(records))
