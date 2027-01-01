"""Check the observation panel and interrupted-run comparison."""

from __future__ import annotations

from copy import deepcopy

import pytest
from scripts.s3 import agile_admissions, agile_pause, trial_pairs, trial_restart
from scripts.v31 import s3_solve


def scan(uid):
    meters = {k: 0 for k in (*s3_solve.METERS, *s3_solve.CLOCKS)}
    meters.update(property_cpu_ns=2, contracts_cpu_ns=3)
    return dict(meters, uid=uid, k=200, label="Scan", phases=[meters], solver_cpu_ns=5)


def test_panel_expansion_only_for_scoring(monkeypatch, tmp_path):
    tag = "s6d"
    small = next(u for u in trial_pairs.matrix.main.IDS if u not in s3_solve.PANEL)
    original = s3_solve.PANEL
    with pytest.raises(AssertionError):
        s3_solve._accounting(scan(small))
    monkeypatch.setattr(trial_pairs.matrix, "baseline", lambda *a: None)
    recorded = []

    def panel(root, job, folder, uid, mode, verify):
        assert set(s3_solve.PANEL) == set(trial_pairs.matrix.main.IDS)
        s3_solve._accounting(scan(uid))
        for invalid in (scan(100002), dict(scan(uid), k=128), dict(scan(uid), property_cpu_ns=4)):
            with pytest.raises(AssertionError):
                s3_solve._accounting(invalid)
        recorded.append(uid)

    monkeypatch.setattr(trial_pairs.s3_post, "panel", panel)
    for prefix, names in (
        (tag, ("B", "L", "Scan")),
        (tag + "_proof", ("B", "L", "Scan")),
        ("s6c_proof", ("B",)),
    ):
        for name in names:
            f = trial_pairs.filename(tmp_path, prefix, "full", small, name, 200)
            f.parent.mkdir(exist_ok=True, parents=True)
            f.write_text("{}")
    trial_pairs.score(tmp_path, tag, tmp_path, small, "full", False)
    assert recorded == [small] and s3_solve.PANEL is original


def test_replacement_ignores_only_documented_clocks():
    raw = {k: 10 for k in trial_restart.TIMER}
    raw.update(
        phases=[{"property_cpu_ns": 1, "proofs": 1}],
        local_budget={"cpu_used_ms": 88, "limit": 500},
        schedule={"planning_ns": 200, "costs": [[6, False, 15, False]]},
        projection={"telemetry": [["refinement_budget", [["cpu_used_ms", 1], ["limit", 500]]]]},
        edges=[[0, 1]],
        raw=[[0, 1]],
    )
    normalized = trial_restart.normalize(deepcopy(raw))
    alt = deepcopy(raw)
    alt["cpu_ns"] += 2
    alt["schedule"]["costs"][0][0] += 8
    assert trial_restart.normalize(deepcopy(alt)) == normalized
    alt["schedule"]["costs"][0][1] = True
    assert trial_restart.normalize(deepcopy(alt)) != normalized
    alt = deepcopy(raw)
    alt["projection"]["telemetry"][0][1][1][1] = 501
    assert trial_restart.normalize(deepcopy(alt)) != normalized
    alt = deepcopy(raw)
    alt["edges"] = []
    assert trial_restart.normalize(deepcopy(alt)) != normalized


def test_pause_tracks_the_entire_queue():
    entry = agile_pause.read(agile_pause.FILE)
    assert sum(agile_pause.check(entry).values()) == 72
    entry["cells"].pop()
    with pytest.raises(AssertionError):
        agile_pause.check(entry)


@pytest.mark.parametrize("key", ["native", "raw", "owner"])
def test_duplicate_admissions_require_exact_prior_receipts(key):
    rows = agile_admissions.read(agile_admissions.FILE)
    assert agile_admissions.validate(rows) == (7, 5, 2, 5)
    for r in ("before", "after"):
        rows[0][r][key] = not rows[0][r][key]
    with pytest.raises(AssertionError):
        agile_admissions.validate(rows)
