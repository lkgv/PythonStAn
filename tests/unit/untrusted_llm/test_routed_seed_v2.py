"""Dispatch preparation cannot turn result-slot hints into facts at an unrelated call."""

from types import SimpleNamespace

from pythonstan.untrusted_llm.routed_seed import Route, RoutedSeed, anchors


class Intern:
    def __init__(self, values):
        self.values = values

    def get_slot(self, slot):
        owner, kind, version = self.values[slot]
        return SimpleNamespace(
            kind=SimpleNamespace(value=kind), owner_id=owner, version_tag=version
        )


def test_routes_by_owner_reject_conflict_and_versions():
    i = Intern(
        {
            1: (42, "CallTargetAnchor", ()),
            2: (43, "Var", ()),
            3: (44, "CallTargetAnchor", (1,)),
            4: (45, "CallTargetAnchor", ()),
            5: (45, "CallTargetAnchor", ()),
        }
    )
    assert anchors([(s, 101, "other") for s in i.values], i) == {42: 1}


def test_choice_and_abstention():
    r = Route(1, 42, "module.run", 17, ("module.A.run", "module.B.run"), 1)
    assert RoutedSeed().select(r) == "module.A.run"
    assert RoutedSeed({}).select(r) is None
    assert RoutedSeed({}, fallback=True).select(r) == "module.A.run"
    assert RoutedSeed({("module.run", 17, 42): "absent"}).select(r) is None
    assert RoutedSeed({("module.run", 17, 42): "module.B.run"}).select(r) == "module.B.run"


def test_no_static_seed_from_a_lexical_fallback():
    r = Route(1, 42, "module.run", 17, ("module.A.run",), 0)
    assert RoutedSeed().select(r) is None
