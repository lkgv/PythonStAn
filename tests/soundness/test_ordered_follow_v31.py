"""The property snapshot remains open when the receiving object enables a child lookup."""

from __future__ import annotations

import pytest
from tests.soundness.test_ordered_property_v31 import request, run, stats, edges, evidence
from pythonstan.tcb_core.gates import witness_publication_v31 as pub

SRC = """class Settings:
    def __getattr__(self, name):
        return self.values[name]
    def __setattr__(self, name, val):
        pass
    @property
    def timezone(self):
        return 'utc'

class Box:
    def __init__(self):
        self._config = Settings()
    def get_config(self):
        return self._config
    config = property(get_config)

def route(x):
    return x.config.active
"""


def children(out):
    return [z for z in pub.current(out.pt_solver).proof if z.operation.startswith("indirect_")]


def activated(folder, src):
    return run(folder, src, request(src, attribute="config"))


@pytest.mark.parametrize(
    "op,destination",
    [
        ("return x.config.active", "__getattr__"),
        ("return x.config.timezone", "timezone"),
        ("y = x.config\n    return y.active", "__getattr__"),
        ("x.config.enabled = 1", "__setattr__"),
    ],
)
def test_follow_signed_constructor(tmp_path, op, destination):
    src = SRC.replace("return x.config.active", op)
    before = run(tmp_path, src)
    assert not children(before)
    out = activated(tmp_path, src)
    [entry] = children(out)
    assert entry.proof.request is not None
    assert not entry.exact and entry.receiver.ident is None and entry.proof.anchor is None
    assert len(entry.proof.path) == 7
    assert all(
        ("app.route", "app.Settings." + destination) in e for e in edges(out, "HeuristicSeed")
    )
    assert edges(before, "Exact") == edges(out, "Exact")
    assert repr(before.pt_solver._vals) == repr(out.pt_solver._vals)
    assert stats(out)["ordered_chain_accepted"] == 1


@pytest.mark.parametrize(
    "old,new",
    [
        ("return self._config", "return self.other"),
        ("return self._config", "return self._config()"),
        ("return self._config", "return Settings()"),
        ("return self._config", "return self._config if self else None"),
        ("return self._config", "if self: return self._config\n        return None"),
        ("self._config = Settings()", "self._config = external()"),
        ("self._config = Settings()", "self._config = Settings(1)"),
        ("self._config = Settings()", "self._config = Settings()\n        self._config = object()"),
        ("self._config = Settings()", "self._config = Settings\n        self._value = Settings()"),
        ("def __init__(self):", "def __init__(self, Settings):"),
        ("def __init__(self):", "def assign(self):"),
        ("class Settings:", "class Settings:\n    active = 1"),
        ("class Settings:", "class Settings:\n    def __getattribute__(self, key): return None"),
        ("class Settings:", "class Settings:\n    def __new__(cls): return object()"),
        ("def __getattr__(self, name):", "def unmatched(self, name):"),
        ("def __getattr__(self, name):", "def __getattr__(self, name, value):"),
        ("return x.config.active", "a = x.config\n    a = object()\n    return a.active"),
        ("return x.config.active", "a = x.config\n    return other.active"),
        ("return x.config.active", "return x.config.__class__"),
    ],
)
def test_missing_or_incompatible_link_does_not_erase_first_hop(tmp_path, old, new):
    src = SRC.replace(old, new)
    out = activated(tmp_path, src)
    assert not children(out)
    assert evidence(out)


def test_decorated_duplicate_keeps_original_route(tmp_path):
    src = SRC.replace("    def get_config", "    @property\n    def config").replace(
        "    config = property(get_config)", ""
    )
    before = run(tmp_path, src)
    out = activated(tmp_path, src)
    assert stats(out)["ordered_covered"] == stats(out)["ordered_chain_covered"] == 1
    assert not evidence(out) and not children(out)
    assert all(
        ("app.route", "app.Settings.__getattr__") in e for e in edges(before, "HeuristicSeed")
    )
    assert edges(before, "HeuristicSeed") == edges(out, "HeuristicSeed")
    assert edges(before, "Exact") == edges(out, "Exact")
