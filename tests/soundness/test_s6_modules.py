"""Module stratification covers each lexical ordinal once and conserves the totals."""
from copy import deepcopy

import pytest

from scripts.s3 import study_modules as modules


def test_slot_loss_differs_from_net_change_and_open_membership():
    earlier = [4, -2, 1, 3, -1, 2, 1, 3, 4]
    later = [-4, 1, 3, 0, -3, 2, -1, 3, 2]
    view = modules.impact(earlier, later, {0, 4}, "RSVVSRSVV", range(9))
    assert view == dict(observed=9, prior=7, kept=4, current=5, lost=3, opened=2, removed=1, gained=1,
                        lost_returns=1, lost_receiver_names=1, lost_others=1, reopened_missing=1)


def test_module_ranges_match_the_signed_production_partition(monkeypatch):
    monkeypatch.setattr(modules, "driver", lambda uid, module: module.endswith("test"))
    v = dict(uid=6, order="sequence", groups=[("package", "RV"), ("package.test", "VS")])
    old = dict(order="sequence", production=[0, 1], outputs=dict(L=dict(receipt="x", states=[1, 2, -2, 2])))
    assert modules.validate(v, 6, old) == 4
    for broken in (dict(old, order="wrong"), dict(old, production=[0, 3])):
        with pytest.raises(AssertionError):
            modules.validate(v, 6, broken)
    with pytest.raises(AssertionError):
        modules.validate(dict(v, groups=[("package", "E")]), 6, old)
    new = deepcopy(old)
    new["outputs"]["L"].update(receipt="y", positive_misses=[0], states=[-1, 2, 2, 2])
    a, b = modules.breakdown(6, "full", v, old, new)
    assert (a["reopened_missing"], b["gained"]) == (1, 1)
    assert list(modules.breakdown(6, "library", v, old, new)) == [dict(a, mode="library")]
