"""Positive and adversarial identity checks for concrete inclusion."""
from __future__ import annotations

import sys
from types import ModuleType

from pythonstan.clients_and_eval.runtime_identity import RuntimeIdentity, observe
from pythonstan.clients_and_eval.state_inclusion_auditor import (
    audit_state_inclusion,
    issubtype_or_concretizes,
    witnessed_inclusion,
)
from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord


def test_real_metaclass_and_qualified_argument():
    class Factory(type):
        def __getattribute__(self, name):
            raise RuntimeError("must bypass user-defined attributes")

    class Box(metaclass=Factory):
        pass

    proof = observe(Box, {})
    assert proof.is_class and proof.resolution == "lexical"
    assert proof.class_name.endswith(".<locals>.Box")
    assert proof.match_class("builtins.type")
    actual = f"builtins.type[{proof.class_name}]"
    assert proof.match_class(actual) and not proof.match_class("builtins.type[other.Box]")
    site = ("pkg.sub", "make", "result")
    truth = {site: frozenset({"pkg.Factory"})}
    ids = {(site, "pkg.Factory"): frozenset({proof})}

    def errors(t, ev):
        records = [NormalizedTypeRecord(*site, (t,), False)]
        result = audit_state_inclusion(records, truth, identities=ev)
        assert result.certified_closed_sites == 1
        return result.certified_closed_violations

    assert errors(actual, {}) == 1
    assert errors(actual, ids) == 0
    assert errors("builtins.type[other.Box]", ids) == 1


def test_type_spoof_and_name_suffix_are_insufficient():
    class PretendMeta:
        @property
        def __class__(self):
            return type

    proof = observe(PretendMeta(), {})
    assert not proof.is_class
    assert not issubtype_or_concretizes("mod.PretendMeta", "builtins.type")
    events = frozenset({proof, RuntimeIdentity(True)})
    assert not witnessed_inclusion("mod.PretendMeta", ["builtins.type"], {}, events)


def test_pytest_module_path_requires_origin_and_identical_binding(monkeypatch):
    name = "test_helper"
    mod = ModuleType(name)
    mod.__file__ = "/private/tests/test_helper.py"
    files = {mod.__file__: "tests.test_helper"}
    monkeypatch.setitem(sys.modules, name, mod)
    cls = type("Example", (), {"__module__": name})
    mod.Example = cls
    obj = cls()
    proof = observe(obj, files)
    label = "test_helper.Example"
    predicted = ["tests.test_helper.Example"]
    assert proof.file_label == predicted[0]
    assert not witnessed_inclusion(label, predicted, {})
    assert witnessed_inclusion(label, predicted, {}, frozenset({proof}))
    assert not observe(obj, {mod.__file__: "other.test_helper"}).file_label
    assert not observe(obj, {mod.__file__: "tests.test_mismatch"}).file_label
    assert not observe(obj, {}).file_label
    mod.Example = type("Example", (), {"__module__": name})
    assert not observe(obj, files).file_label
    assert not witnessed_inclusion(
        label, predicted, {}, frozenset({proof, observe(obj, files)})
    )
