"""An outer-type observation is evidence about one value, with separate target checks."""

import sys
from types import ModuleType

import pytest
from scripts.v31.class_evidence import inspect_class, is_class_object
from scripts.v31.identity_audit import class_check, decide, erase, events, observations


class ActualMeta(type):
    @property
    def __mro__(cls):
        raise AssertionError("untrusted descriptor")

    def __subclasscheck__(cls, other):
        raise AssertionError("untrusted check")


class Real(metaclass=ActualMeta):
    pass


class SpuriousMeta(metaclass=ActualMeta):
    @property
    def __class__(self):
        return type

    def __repr__(self):
        raise AssertionError("untrusted representation")


def test_mro_descriptor_ignores_spoofed_type():
    assert not is_class_object(SpuriousMeta())
    assert inspect_class(SpuriousMeta()) == (False, "", "other")
    assert inspect_class(Real) == (True, __name__ + ".Real", "identical")


def test_module_rebinding_changes_receipt(monkeypatch):
    module = ModuleType("test_identity_fixture")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    cls = type("C", (), {"__module__": module.__name__})
    assert inspect_class(cls)[-1] == "unresolved"
    module.C = cls
    assert inspect_class(cls)[-1] == "identical"
    module.C = type("C", (), {"__module__": module.__name__})
    assert inspect_class(cls)[-1] == "unresolved"


def test_local_classes_are_names_only():
    class A:
        pass

    assert inspect_class(A) == (True, __name__ + "." + A.__qualname__, "local")
    assert inspect_class(int) == (True, "builtins.int", "identical")


def test_nested_binding_not_overcredited():
    nested = type("C", (), {"__module__": __name__, "__qualname__": "ActualMeta.C"})
    assert inspect_class(nested)[-1] == "unresolved"


SUPPORT = ("f.SomeMeta", True, "f.C", "identical")
TARGET = "builtins.type[f.C]"


def check(*rows, truth=("f.SomeMeta",), missed=("f.SomeMeta",), target=(TARGET,)):
    return class_check(list(target), truth, missed, set(rows))


@pytest.mark.parametrize(
    "row",
    [
        ("f.SomeMeta", False, "f.C", "identical"),
        ("f.SomeMeta", 1, "f.C", "identical"),
        ("f.SomeMeta", True, "f.D", "identical"),
        ("f.SomeMeta", True, "f.C", "unresolved"),
        ("f.SomeMeta", True, "f.C", "local"),
        ("f.SomeMeta", True, "", "identical"),
        ("other", True, "f.C", "identical"),
    ],
)
def test_identity_cannot_be_inferred_from_name_or_one_good_observation(row):
    assert check(row) == "unresolved"
    if row[1] != 1 or type(row[1]) is bool:
        assert check(row, SUPPORT) == "unresolved"


def test_all_observed_labels_must_match():
    assert check(SUPPORT) == "module_identity"
    assert check(SUPPORT, target=(TARGET, TARGET)) == "unresolved"
    assert check(SUPPORT, truth=("f.SomeMeta", "f.M")) == "unresolved"
    assert check(SUPPORT, missed=()) == "unresolved"
    assert check() == "unresolved"
    assert (
        check(
            ("M", True, "f.<locals>.C", "local"),
            truth=("M",),
            missed=("M",),
            target=("builtins.type[f.<locals>.C]",),
        )
        == "local_name"
    )
    assert (
        check(
            ("M", True, "f.<locals>.C", "identical"),
            truth=("M",),
            missed=("M",),
            target=("builtins.type[f.<locals>.C]",),
        )
        == "unresolved"
    )


def test_require_exact_coverage_and_closed_prediction():
    event = dict(closed_pred=["builtins.type"], truth=["f.SomeMeta"], missed=["f.SomeMeta"])
    pair = {SUPPORT}
    row = ["f", "scope", "C", [TARGET], False]
    assert decide(event, [row], pair, pair) == "module_identity"
    for matches in ([], [row, row], [[*row[:-1], True]]):
        assert decide(event, matches, pair, pair) == "unresolved"
    assert decide(event, [row], pair, set()) == "unresolved"
    assert decide(dict(event, closed_pred=["f.C"]), [row], pair, pair) == "unresolved"


def test_projection_preserves_every_original_type_and_collapses_duplicates():
    original = ("f", "scope", 10, "C", "f.SomeMeta", "return")
    trace = {
        "types": {
            "passed": [
                ["f", "scope", 10, "C", [*SUPPORT], "return"],
                ["f", "scope", 10, "C", [*SUPPORT[:-1], "unresolved"], "return"],
            ]
        },
        "run": True,
    }
    assert erase(trace) == dict(types={"passed": [original]}, run=True)
    assert len(events(trace, {("f", "scope", "C")})) == 2
    assert not events(trace, {("f", "scope", "D")})


def test_projection_changes_are_reported_as_failure():
    original = [dict(kind=k, digest="p") for k in ("profile", "monitor")]
    rows = [dict(kind=p["kind"], capture="a" * 64, projection=p, at_sites=[]) for p in original]
    observations(rows, dict(captures=original))
    rows[1]["projection"] = dict(original[1], digest="x")
    with pytest.raises(AssertionError, match="corpus"):
        observations(rows, dict(captures=original))
