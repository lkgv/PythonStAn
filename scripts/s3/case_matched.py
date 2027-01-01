"""Six precommitted cases per large project. Compare each against its matched ablation."""
from __future__ import annotations

from collections import Counter
import sys
from types import MappingProxyType

from scripts.s3 import case_review, control_paths, examples, placement
from scripts.v31.s3_tables import MODES, emit, read

COMPARE = MappingProxyType({"seed": "-O", "role": "-A", "composite": "-V", "other": "-V"})


def route(case, item, label, guided, comparator):
    if case["category"] != "seed":
        return dict(route="", prior_atoms="", placed="")
    receipt = item["arms"][label]["receipt"]
    data = guided[receipt] if label == "L" else comparator[receipt]["ports"]
    [row] = [r for r in data["rows"] if r["ticket"] == case["where"]["ticket"]]
    assert row["size"] == len(item["arms"][label]["selection"][0])
    return dict(route=row["route"], prior_atoms=row["earlier_atoms"], placed=row["placed"])


def local(case, item, label, policies, guided, comparator):
    result = policies[case["ordinal"], label]
    selected = route(case, item, label, guided, comparator)
    for key in ("eligible", "scheduled", "visited", "interpreted", "physical", "requested",
                "active", "mono", "ordinary_matches", "joint_matches", "verdicts"):
        selected[key] = result[key]
    arm = item["arms"][label]
    for key in ("scope_exports", "scope_joint"):
        selected[key] = len({(u, q) for u, q, _ in arm[key]})
    return selected


def contrast(project, mode, guided, comparator):
    uid, sample = project["uid"], project["examples"]
    group = read(case_review.receipt(uid, mode))
    entries = list(case_review.projection(uid, mode, sample, group))
    by = {(r["example"], r["arm"]): r for r in entries}
    assert len(by) == 48
    for case in sample:
        item = case["modes"][mode]
        category = case["category"]
        base = COMPARE[category]
        data = dict(uid=uid, mode=mode, example=case["ordinal"], request=case["key"],
                    category=category, family=case["family"], reason=case["reason"], base=base,
                    observations=len(item["observed"]), **case_review.solver_effect(item, "L", base))
        for name, label in (("prior", base), ("guided", "L")):
            point = local(case, item, label, by, guided, comparator)
            data.update({name+"_"+k: x for k, x in point.items()})
        yield data


def release(build):
    material = read(examples.SAMPLE)
    guided, control = read(placement.PORTS), read(control_paths.FILE)
    rows = [row for project in material for mode in MODES for row in contrast(project, mode, guided, control)]
    assert len(rows) == 36
    assert Counter(r["category"] for r in rows) == {"seed": 12, "composite": 12, "role": 6, "other": 6}
    emit("case_matched", rows, build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build or no arguments")
    release(bool(sys.argv[1:]))
