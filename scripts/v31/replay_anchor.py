"""Reconcile the call guard against both project views and the two source control arms."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from scripts.v31.anchor_guard import Anchor
from scripts.v31.anchor_measure import cases, gather, proof_inputs
from scripts.v31.indirect import VIEWS
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint, pooled
from scripts.v31.order_report import verify_file
from scripts.v31.replay_receiver import DECISIONS
from scripts.v31.trial_tables import safe_counts, store, tables, transitions


def screen(pre):
    reason = pre["reason"]
    if reason in {"ambiguous_span", "no_unique_anchor"}:
        assert (pre["stmt"] is None) == (reason == "ambiguous_span")
        assert set(pre) == {"stmt", "reason", "offered"}
        return False
    current = Anchor(**{k: v for k, v in pre.items() if k not in ("reason", "offered")})
    assert current.reason() == reason
    assert type(current.ranked) is bool and type(current.exact_edge) is bool
    for field in (current.stmt, current.slot, current.ports, current.exact, current.heuristic):
        assert type(field) is int and field >= 0
    return reason == "open"


def validate_site(row, result, fact, field):
    eligible = screen(row)
    meta, lines, pairs = fact
    value = meta[field]
    assert row["offered"] == bool(value)
    assert result["target"] == value
    assert result["matched"] == (value in pairs)
    assert result["line"] == (value in lines)
    assert not result["line"] or result["matched"]
    active = result["installed"]
    assert not active or (value and eligible)
    assert (result["action"] == "none") == (not active)
    assert active or not result["tags"]
    return dict(
        eligible=eligible,
        offered=bool(value),
        pair_match=result["matched"],
        line_match=result["line"],
        installed=active,
        method=active and result["action"] == "coarse",
        admitted_pair=active and result["matched"],
        admitted_line=active and result["line"],
        raw_seed=active and "HeuristicSeed" in result["tags"],
        admitted_export=active and result["exported"],
        admitted_line_export=active and result["exported"] and result["line"],
    )


def initial(pre):
    return fingerprint(
        dict(
            revision=pre["initial"],
            anchors=pre["anchors"],
            items={
                k: {f: v for f, v in z.items() if f != "offered"} for k, z in pre["items"].items()
            },
        )
    )


def counts(arm, record, proofs):
    evidence = record["evidence"]
    items = evidence["pre"]["items"]
    assert items.keys() == proofs.keys() == evidence["post"].keys()
    field = "model" if arm.endswith("O2") else "static"
    totals = Counter()
    for key, row in items.items():
        post = evidence["post"][key]
        totals.update(validate_site(row, post, proofs[key], field))
    source = record["source"]
    assert source["before"] == source["unchanged"]
    assert source["after"] - source["before"] == totals["installed"]
    if not totals["installed"]:
        assert record["emissions"][0] == record["emissions"][1]
    return totals


def reconcile(arms, model, rows):
    base = model.replace("O2", "S2")
    result = []
    assert len(rows) == 2
    for step, other in enumerate(("before", "after")):
        pair = rows[step]
        for v in VIEWS:
            assert pair[v]["before"] == arms[base]["changes"][v][other]
            assert pair[v]["after"] == arms[model]["changes"][v][other]
        result.append((("line", "anchor")[step] + "." + base + "-to-" + model, pair))
    return result


def screen_rows(uid, trial, mode, spec):
    proofs = proof_inputs(uid)
    arms = trial["arms"]
    assert set(arms) == set(cases(mode)) and trial["project"] == NAMES[uid]
    assert set(trial["contrasts"]) == {k for k in arms if k.endswith("O2")}
    assert len({initial(a["evidence"]["pre"]) for a in arms.values()}) == 1
    for arm, record in sorted(arms.items()):
        assert record["evidence"]["offers"] == fingerprint(spec)
        stats = counts(arm, record, proofs)
        yield dict(project=NAMES[uid], arm=arm, protected=len(proofs), **stats)


def collected(data, mode):
    assert set(data) == set(map(str, DEV))
    spec = json.loads(DECISIONS.read_text())
    steps = []
    safety = []
    screens = []
    for uid in DEV:
        trial = data[str(uid)]
        project = NAMES[uid]
        screens.extend(screen_rows(uid, trial, mode, spec[str(uid)]))
        arms = trial["arms"]
        for key, r in sorted(arms.items()):
            steps.extend(transitions(project, "guard." + key, r["changes"]))
            safety.append(safe_counts(project, key, r, mode))
        for model, rows in sorted(trial["contrasts"].items()):
            for name, pair in reconcile(arms, model, rows):
                steps.extend(transitions(project, name, pair))
    fields = {k for r in screens for k in r}
    clean = [
        {k: int(r.get(k, 0)) if k not in ("project", "arm") else r[k] for k in sorted(fields)}
        for r in screens
    ]
    return steps, safety, pooled(clean, ("arm",), lambda r: {})


def run(mode, directory=None):
    stem = "anchor_" + mode
    record = directory is not None
    data = gather(directory, mode) if record else json.loads((PUB / f"{stem}.json").read_text())
    changes, safety, screened = collected(data, mode)
    if record:
        store(stem, data)
    tables(stem, changes, safety, record)
    verify_file(PUB / f"{stem}_sites.csv", screened, record)
    for r in screened:
        if r["project"] == "Dev-6":
            assert r["protected"] == 72
            print(
                mode,
                r["arm"],
                "eligible",
                r["eligible"],
                "installed",
                r["installed"],
                "exported line matches",
                r["admitted_line_export"],
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (2, 3) or sys.argv[1] not in ("global", "local"):
        raise SystemExit("Use global or local and an optional original trials directory")
    run(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) == 3 else None)
