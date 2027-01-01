"""Revisit every preselected example on the cumulative follow-up's own graph."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import sys

from scripts.s3 import case_diff, case_review, examples, study_pairs, study_results
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import emit, read, receipt, MODES, PANEL

TAG = "s6b"
FILE = PUB / "scale3_s6b_examples.json"


def assemble(base, group, material):
    mode, uid = group["mode"], group["uid"]
    arms = {r["label"]: r for r in group["arms"] if r["k"] == 200}
    items = [dict(case["modes"][mode], arms={}) for case in material]
    for label in examples.ARMS:
        raw = read(filename(base, TAG, mode, uid, label, 200))
        assert (raw["uid"], raw["mode"], raw["label"], raw["k"]) == (uid, mode, label, 200)
        case_diff.project(raw, arms[label], items)
    return dict(uid=uid, mode=mode, receipt=digest(group), arms=[r["arms"] for r in items])


def attach(anchors, groups, data):
    remaining = set(groups)
    out = deepcopy(anchors)
    for item in data:
        uid, mode = key = item["uid"], item["mode"]
        assert key in remaining
        remaining.remove(key)
        group = groups[key]
        assert digest(group) == item["receipt"]
        for case, commands in zip(out[uid], item["arms"], strict=True):
            assert set(commands) == set(examples.ARMS)
            previous = case["modes"][mode]["arms"]
            for label, current in commands.items():
                old = previous[label]
                assert (current["requested"], current["selection"]) == (old["requested"], old["selection"])
            case["modes"][mode]["arms"] = commands
    assert not remaining
    return out


def contrast(old, new, prior, latest):
    for k in ("uid", "mode", "example", "category", "family", "request", "reason", "arm",
              "observed", "requested", "selected", "physical", "eligible", "scheduled"):
        assert old[k] == new[k]
    assert old["receipt"] != new["receipt"]
    spec = {f: new[f] for f in ("uid", "mode", "example", "category", "request", "arm")}
    spec.update(earlier=old["receipt"], current=new["receipt"])
    for key in ("active", "mono", "visited", "interpreted", "ordinary_matches", "joint_matches", "verdicts"):
        spec["old_" + key] = old[key]
        spec["new_" + key] = new[key]
    for key in ("scope_exports", "scope_joint"):
        before, after = ({(u, q) for u, q, _ in obj[key]} for obj in (prior, latest))
        spec[key + "_added"] = len(after - before)
        spec[key + "_removed"] = len(before - after)
    for key in ("exact", "speculative", "exported", "joint"):
        spec[key + "_changed"] = int(new[key] != old[key])
    return spec


def release(base=None):
    anchors = {p["uid"]: p["examples"] for p in read(examples.SAMPLE)}
    assert tuple(anchors) == PANEL
    groups = {(u, m): read(study_results.path(TAG, u, m)) for u in PANEL for m in MODES}
    for g in groups.values():
        study_pairs.check(TAG, g)
    if base:
        use(FILE, [assemble(base, g, anchors[u]) for (u, _), g in groups.items()])
    followup = attach(anchors, groups, read(FILE))
    current, deltas = [], []
    for u, m in groups:
        first, last = anchors[u], followup[u]
        case_review.verify_modes(u, last)
        original = case_review.projection(u, m, first, read(receipt(u, m)))
        changed = case_review.projection(u, m, last, groups[u, m])
        for old, new in zip(original, changed, strict=True):
            index, arm = new["example"], new["arm"]
            records = [batch[index]["modes"][m]["arms"][arm] for batch in (first, last)]
            current.append(new)
            deltas.append(contrast(old, new, *records))
    assert len(deltas) == len(current) == 288 and len({r["request"] for r in deltas}) == 18
    emit(TAG + "_case_contrasts", current, bool(base))
    emit(TAG + "_case_changes", deltas, bool(base))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or (args and (len(args) != 2 or args[0] != "--build")):
        raise SystemExit("Use --build STAGING or no arguments")
    release(Path(args[1]) if args else None)
