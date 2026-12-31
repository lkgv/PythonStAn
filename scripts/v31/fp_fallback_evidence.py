"""Evaluate the paired global fallback intervention after solving. No oracle imports in routing."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.fp_directory import WORK
from scripts.v31.fp_frame_control import menu
from scripts.v31.native import DEV, is_test, pairs, truth_for, write
from scripts.v31.native_report import PUB, fingerprint

OUT = PUB / "fallback_interventions.json"


def read(name, uid):
    raw = json.loads((WORK / name / f"{uid}.json").read_text())
    assert raw["settled"] and not raw["exhausted"]
    return raw


def production(d):
    return {e for e in d if not any(map(is_test, e))}


def score(r, truth, base):
    accepted = r["accepted"]
    proposals = sorted((q, line, s, t) for q, line, s, _, t, a, *_ in accepted if a)
    assert len(proposals) <= 200
    row = dict(
        proposed=len(proposals), accepted=r["activation"]["open_seed_accepted"],
        hash=fingerprint(proposals), frames=r.get("frames"), unplaced=r.get("unplaced"),
        skipped=r.get("stats", {}).get("unbound fallback skipped"),
        export_hash=fingerprint(r["edges"]), native_hash=fingerprint(r["raw"]),
    )
    for name, view in (("production", production), ("all", set)):
        exported = view(pairs(r["edges"]))
        exact = pairs(e for e in r["edges"] if e[-1] == "Exact")
        prior = view(pairs(base["edges"]))
        hits = exported & truth
        row[name] = dict(
            exported=len(exported), hits=len(hits), exact=len(exact & hits),
            gained=len(hits - prior), lost=len((prior & truth) - hits),
            new_unmatched=len(exported - truth - prior),
            removed_unmatched=len(prior - truth - exported),
        )
    return row


def _witness_rows(early, late, data, dropped):
    recovered = []
    for edge in sorted(dropped):
        def witness(r):
            return [x[2:] for x in r["edges"] if edge in pairs([x])]
        recovered.append(dict(
            pair=edge, before=witness(early), after=witness(late),
            restored=witness(data["split_second"]), ready=witness(data["split_ready"]),
        ))
    return recovered


def cases(early, late, truth):
    group = ("shared", "split", "shared_last", "split_last", "shared_old", "split_old",
             "shared_added", "split_removed", "split_added", "split_first", "split_second",
             "split_ready", "shared_ready")
    data = {k: read("frame-controls/" + k, 41) for k in group}
    controls = {k: score(r, truth, late) for k, r in data.items()}
    old, new = menu(early["accepted"]), menu(late["accepted"])
    direct = sorted(k for k in old if k not in new and "." not in old[k].split(":")[-1])
    original = production(truth & pairs(early["edges"]))
    dropped = original - pairs(late["edges"])
    assert len(dropped) == len(direct) == 4
    recovered = _witness_rows(early, late, data, dropped)
    starts = {}
    for tag in ("split_removed", "split_first", "split_second", "split_added"):
        r = data[tag]
        starts[tag] = sorted(
            (q, line, t, p) for q, t, line, p in r["raw"]
            if q in {k[0] for k in direct} and t in {e[0] for e in dropped}
        )
    return dict(
        results=controls, recovered=recovered, upstream=starts,
        deleted=sorted(old.items() - new.items()), added=sorted(new.items() - old.items()),
    )


def inclusion(folder, uid, trial):
    from scripts.v31.fp_inclusion import audit, counts, inventory, structure, tables

    phase, mode, truth, proof = next(tables(folder, uid))
    assert (phase, mode) == ("passed", "both")
    rows = audit(structure(uid), truth, proof, inventory(trial))
    return {k: counts(rows, k == "production") for k in ("production", "all")}


def collect(folder):
    report = {}
    for uid in DEV:
        early, late = (read(f"{x}/O2", uid) for x in ("native-b", "p57"))
        trial = read("frame-controls/split_ready", uid)
        truth = truth_for(uid)[0]
        report[str(uid)] = {
            name: score(r, truth, late)
            for name, r in [("M50", early), ("M57", late), ("ready", trial)]
        }
        report[str(uid)]["ready"]["inclusion"] = inclusion(folder, uid, trial)
        if uid == 41:
            report["furl"] = cases(early, late, truth)
    return report


def _check_inclusion(data):
    for view in ("production", "all"):
        tests = [data[str(uid)]["ready"]["inclusion"][view] for uid in DEV]
        assert not any(r["closed_violations"] or r["dead"] for r in tests)
        print(view, {k: sum(r[k] for r in tests) for k in sorted(tests[0])})


def verify(data):
    for tag in ("M50", "M57", "ready"):
        rows = [data[str(uid)][tag] for uid in DEV]
        total = sum(r["accepted"] for r in rows)
        for view in ("production", "all"):
            print(tag, view, total, {k: sum(r[view][k] for r in rows) for k in sorted(rows[0][view])})
    _check_inclusion(data)
    _compare_cases(data)


def _recovered(data):
    for r in data["furl"]["recovered"]:
        assert not r["after"] and r["before"] and r["ready"] and r["restored"]
        assert all(x[1] == "HeuristicSeed" for k in ("before", "ready", "restored") for x in r[k])


def _compare_cases(data):
    ctrl = data["furl"]["results"]
    for key, row in sorted(ctrl.items()):
        assert row["frames"]["mixed_frames"] == 0
        assert row["production"]["exact"] == 146
        print(key, row["proposed"], row["accepted"], row["production"]["hits"])
    # Two bare methods in the historical menu lack open anchors under the split.
    assert ctrl["shared_old"]["unplaced"] == 0 and ctrl["split_old"]["unplaced"] == 2
    for suffix in ("_added", "_last", "_ready"):
        a, b = (ctrl[c + suffix] for c in ("split", "shared"))
        assert a["hash"] == b["hash"] and a["accepted"] == b["accepted"]
        assert a["production"]["hits"] == b["production"]["hits"]
    for first, second in (
        ("split_added", "split_second"), ("split_removed", "split_first"),
        ("split_old", "split_added"), ("split_last", "split_removed"),
    ):
        assert ctrl[first]["production"] == ctrl[second]["production"]
    assert ctrl["split_added"]["accepted"] - ctrl["split_removed"]["accepted"] == 4
    _recovered(data)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use assertions")
    if len(sys.argv) == 3 and sys.argv[1] == "--record":
        obj = collect(Path(sys.argv[2]))
        verify(obj)
        write(OUT, obj)
    else:
        verify(json.loads(OUT.read_text()))
