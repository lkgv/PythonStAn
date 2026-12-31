"""An open frame is not an allocation, even for an ordinary instance method."""
from __future__ import annotations

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.backfill.demand_producer_worklist import DeterministicProtocolBridge
from tests.soundness.test_provenance_contexts import Value, entry, local, solve
from tests.soundness.test_verified_dispatch import exact


def derive(s, method, name, arg):
    slot = local(s, name, method)
    s.add_base_fact(slot, arg)
    s.solve_to_fixpoint()
    bridge = DeterministicProtocolBridge(s._sym_index, s, s._intern, s._norm)
    return bridge.derive_var_exact(s._by_name[method].scope_id, name, s)


CLASS = """class Parent:
    def called(self): return 1
    def send(self): return self.called()
    @classmethod
    def make(cls): return cls()
class Sub(Parent):
    def called(self): return 2
class Other: pass
p=Parent()
q=Other()
"""


@pytest.mark.parametrize("method,name", [("send", "self"), ("make", "cls")])
@pytest.mark.parametrize("use", ("open", "seed", "exact", "both"))
def test_bridge_requires_an_independent_entry(method, name, use):
    s = solve(CLASS)
    q = "example.Parent." + method
    slot = local(s, name, q)
    assert not s._slot(slot).v_exact
    bits = entry(s, "p" if name == "self" else "Parent").v_exact
    other = entry(s, "q" if name == "self" else "Other").v_exact
    empty = Value.bottom().v_exact
    assert bits and other and bits != other
    v = Value(v_exact=bits if use in ("exact", "both") else empty,
              v_heur=other if use in ("seed", "both") else empty,
              omega_open=s._open(StmtId(173)).omega_open)
    assert derive(s, q, name, v) == v.v_exact
    assert s._slot(slot) == v and s.settled_publication() is not None


FORWARD = """class Root:
    def __new__(cls, *args, **kw):
        return object.__new__(cls)
class Parent(Root):
    def called(self): return 1
class Sub(Parent):
    def called(self): return 2
    def send(self):
        fn = self.called
        return fn()
sub=Sub()
result=sub.send()
"""


def test_transparent_allocator_supports_the_actual_constructor():
    s = solve(FORWARD)
    values = entry(s, "sub")
    assert {s._intern.get_atom(a).qualname for a in values.v_exact} == {"example.Sub"}
    assert len(values.v_exact) == 1
    (alloc,) = values.v_exact
    assert s._intern.get_atom(alloc).alloc_stmt_id is not None
    assert values.omega_open  # The ordinary hook still has unresolved effects.
    supported = {e[:2] for e in exact(s.call_edges())}
    assert ("example.Sub.send", "example.Sub.called") in supported
    assert ("example.Sub.send", "example.Parent.called") not in supported


@pytest.mark.parametrize("old,new", [
    ("class Root:", "object=unknown\nclass Root:"),
    ("class Root:", "from other import *\nclass Root:"),
    ("class Root:", "import builtins\nclass Root:"),
    ("class Root:", "def edit():\n    global object\n    object=unknown\nclass Root:"),
    ("cls, *args", "cls, object=None, *args"),
    ("cls, *args", "cls, required, *args"),
    ("object.__new__(cls)", "object.__new__(Root)"),
    ("object.__new__(cls)", "unknown.__new__(cls)"),
    ("return object", "if cls: return None\n        return object"),
    ("return object", "object = unknown\n        return object"),
    ("def __new__", "@unknown\n    def __new__"),
])
def test_forwards_only_the_unshadowed_builtin_and_bound_first_parameter(old, new):
    assert old in FORWARD
    s = solve(FORWARD.replace(old, new))
    assert all(s._intern.get_atom(a).qualname == "None" for a in entry(s, "sub").v_exact)
    assert not any(e[0] == "example.Sub.send" for e in exact(s.call_edges()))
