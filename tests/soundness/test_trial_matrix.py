"""A trial may change only the registered property decisions."""
from __future__ import annotations

import pytest

from scripts.s3 import trial_matrix as trial

R = dict(request="prop", task=dict(kind="PropertyInvocation"))
ROWS = [R, dict(request="role", scopes=[]), dict(request="seed",site=1),
        dict(request="envelope",task=dict(kind="ClassEnvelope"))]
VOTES = {r["request"]: dict(value=i) for i, r in enumerate(ROWS)}
PATCH = dict(reason="request", members=["m.C.run"])


def test_controls_are_the_same_objects():
    new = trial.overlay(ROWS, VOTES, {"prop": PATCH})
    assert new["prop"] == PATCH
    assert all(new[k] is VOTES[k] for k in VOTES if k != "prop")
    assert VOTES["prop"] == dict(value=0)


@pytest.mark.parametrize("patch", [
    {}, {"prop": PATCH, "seed": PATCH}, {"prop": dict(PATCH, via=["field"])},
    {"prop": dict(PATCH, reason="abstain")}, {"prop": dict(PATCH, members=["f"]*2)},
    {"prop": dict(PATCH, members=[])}, {"prop": dict(PATCH, members=list("abcde"))},
    {"prop": dict(PATCH, members=[False])}, {"role": PATCH},
])
def test_invalid_patch_cannot_replace_a_decision(patch):
    with pytest.raises(AssertionError):
        trial.overlay(ROWS, VOTES, patch)


def test_no_new_baseline_in_trial():
    for tag in trial.TAGS:
        rows = trial.selected(tag)
        assert set(rows) <= set(trial.main.selected("s6c"))
        assert {x[0] for x in rows.values()} == set(trial.main.IDS)
        assert {x[2] for x in rows.values()} == ({"L","Scan"} if tag == "s6d" else {"L"})
        assert len(rows) == {"s6d":36, "s6dr":9, "s6dn":9}.get(tag, 18)
    with pytest.raises(AssertionError):
        trial.selected("none")


def test_telemetry_path_is_per_treatment(tmp_path, monkeypatch):
    invoked = []
    original = trial.sprint_telemetry.use
    name = "17:full:L:200"
    target = tmp_path/"receipt"
    target.write_text("sealed")
    monkeypatch.setattr(trial, "use", lambda p, data: invoked.append((p, data)))
    with trial.monitor(tmp_path,"s6cl", name, target):
        assert not invoked
    assert trial.sprint_telemetry.use is original
    (p, data), = invoked
    assert p == tmp_path/"s6cl_search"/"17_full_L_200.json"
    assert data["cell"] == name and not data["branches"] and not data["events"]
    assert not (tmp_path/"s6c_search").exists()
