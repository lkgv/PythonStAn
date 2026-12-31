"""Entry assumptions can withdraw a negative but cannot supply new positive evidence."""

from __future__ import annotations

from itertools import product
from types import SimpleNamespace as Unit

import pytest

from pythonstan.clients_and_eval import library_reachability_v31 as library
from pythonstan.tcb_core.ir_nodes import ScopeKind as K


class Project:
    def __init__(self):
        self.units = {}

    def add(self, i, kind, parent, name):
        self.units[i] = Unit(scope_id=i, parent_scope_id=parent, kind=kind, qualname=name)

    def get_scope_unit(self, i):
        return self.units[i]

    def scope_ids_in_project(self):
        return self.units.keys()


def project():
    facts = Project()
    for i, (kind, parent, name) in enumerate(
        [
            (K.MODULE, None, "m"),
            (K.CLASS, 0, "m.Container"),
            (K.CLASS, 1, "m.Container.Sub"),
            (K.FUNCTION, 2, "m.Container.Sub.get"),
            (K.FUNCTION, 1, "m.Container._private"),
            (K.FUNCTION, 0, "m.reader"),
            (K.FUNCTION, 5, "m.reader.<locals>.f"),
            (K.CLASS, 5, "m.reader.<locals>.Nested"),
            (K.FUNCTION, 7, "m.reader.<locals>.Nested.call"),
            (K.CLASS, 0, "m._Hidden"),
            (K.FUNCTION, 9, "m._Hidden.show"),
            (K.FUNCTION, 1, "m.Container.__special__"),
            (K.FUNCTION, 0, "m.<lambda>"),
            (K.FUNCTION, 41, "broken"),
            (K.CLASS, 14, "m.Cyclic"),
            (K.FUNCTION, 14, "m.Cyclic.attr"),
        ]
    ):
        facts.add(i, kind, parent, name)
    return facts


def test_callable_definitions_only_and_understands_class_chains():
    p, n = library.callable_surfaces(project())
    assert p == {"m.Container.Sub.get", "m.reader", "m.Container.__special__"}
    assert n == p | {"m._Hidden.show", "m.Container._private"}


@pytest.mark.parametrize("a,b", list(product(library.Verdict, repeat=2)))
def test_expansion_never_creates_new_positives_or_negatives(a, b):
    result = library.retreat({"f": a}, {"f": b})
    v = library.Verdict
    if a == v.CERTIFIED_UNREACHABLE and b != a:
        assert result["f"] == v.OPEN_GUARDED_UNKNOWN
    else:
        assert result["f"] == a


def test_mismatched_universe_fails_closed():
    with pytest.raises(ValueError):
        library.retreat({"f": library.Verdict.REACHABLE}, {})


def test_monotonicity_if_expanded_classifier_is_nonmonotone(monkeypatch):
    V = library.Verdict
    p = project()

    def classify(output, graph, roots, hits):
        assert hits == frozenset() and list(graph) == ["a"]
        a = (
            V.REACHABLE
            if "m.reader" in roots and "m._Hidden.show" not in roots
            else V.CERTIFIED_UNREACHABLE
        )
        b = V.REACHABLE if "m._Hidden.show" in roots else V.CERTIFIED_UNREACHABLE
        return None, {"f": a, "g": b, "h": V.REACHABLE, "i": V.CERTIFIED_UNREACHABLE}

    monkeypatch.setattr(library, "classify_three_valued_reachability", classify)
    monkeypatch.setattr(library, "discover_unified_entry_roots", lambda out: frozenset({"m"}))
    trials, _ = library.library_views(Unit(sym_index=p), iter(["a"]))
    assert trials["convention"]["f"] == V.OPEN_GUARDED_UNKNOWN
    assert trials["inclusive"] == dict(
        f=V.OPEN_GUARDED_UNKNOWN, g=V.OPEN_GUARDED_UNKNOWN, h=V.REACHABLE, i=V.CERTIFIED_UNREACHABLE
    )


def test_real_solver_keeps_positive_and_unknown_and_withdraws_two_names(tmp_path):
    from scripts.v31.replay_exposure import session, verify

    verdict = verify(session(tmp_path))
    with pytest.raises(TypeError):
        verdict.verdicts["surface.Menu.__html__"] = library.Verdict.REACHABLE
    with pytest.raises(TypeError):
        verdict.withdrawn["surface.other"] = "fake"


def test_rejects_stale_input_before_export():
    result = Unit(pt_solver=Unit(settled_publication=lambda: None))
    with pytest.raises(ValueError, match="settled"):
        library.assess_library(result)


def test_rejects_drift_during_assessment(monkeypatch):
    result = Unit(pt_solver=Unit(settled_publication=object))
    monkeypatch.setattr(library.CallGraphClient, "extract_call_graph", lambda *x, **kw: ())
    monkeypatch.setattr(library, "library_views", lambda *x: ({}, {}))
    with pytest.raises(ValueError, match="changed"):
        library.assess_library(result)


@pytest.mark.parametrize(
    "before,after",
    [
        (a, b)
        for a in library.Verdict
        for b in library.Verdict
        if a != b and (a.name, b.name) != ("CERTIFIED_UNREACHABLE", "OPEN_GUARDED_UNKNOWN")
    ],
)
def test_expansion_cannot_grant_authority(monkeypatch, before, after):
    token = object()
    result = Unit(pt_solver=Unit(settled_publication=lambda: token))
    first, last = ({"f": v} for v in (before, after))
    mock = dict(closed=first, convention=first, inclusive=last)
    monkeypatch.setattr(library.CallGraphClient, "extract_call_graph", lambda *x, **kw: ())
    monkeypatch.setattr(library, "library_views", lambda *x: (mock, {}))
    with pytest.raises(ValueError, match="negative"):
        library.assess_library(result)
