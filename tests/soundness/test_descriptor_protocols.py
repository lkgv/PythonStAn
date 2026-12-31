"""Check solver slot values and edge provenance, including nested synthetic calls."""
from __future__ import annotations

import pytest
from tests.unit.global_base.test_incremental_solver_v21 import _solve

from pythonstan.tcb_core.lattice import intern_table as ids


def formal(run, qual, name):
    uid = run.solver._by_name["fixture." + qual].scope_id
    key = ids.SlotDescriptor(ids.SlotKind.PARAM, uid, name)
    value = run.solver.get_slot_val(run.intern.intern_slot(key))
    assert value.is_closed_exact() and value.v_exact
    return {
        (d.kind, d.class_qualname or d.qualname)
        for i in value.v_exact if (d := run.intern.get_atom(i))
    }


def targets(run):
    return {
        (e.callsite_line, e.callee_qualname)
        for e in run.solver.call_edges() if e.provenance == "Exact"
    }


def test_callable_property_keeps_two_edges_and_disjoint_argument_vectors():
    run = _solve("""\
        def apply(key, *, mode): return key
        class Stream:
            @property
            def send(self): return apply
        s = Stream()
        value = s.send('status', mode=3)
    """)
    assert {(6, "fixture.Stream.send"), (6, "fixture.apply")} <= targets(run)
    assert formal(run, "Stream.send", "self") == {(ids.AtomKind.INSTANCE, "fixture.Stream")}
    assert formal(run, "apply", "key") == {(ids.AtomKind.CONST_STR, "'status'")}
    assert formal(run, "apply", "mode") == {(ids.AtomKind.CONST_INT, "3")}


def test_static_and_class_methods_through_class_instance_and_alias():
    run = _solve("""\
        class Codec:
            @staticmethod
            def parse(source, flags=1): return source
            @classmethod
            def make(cls, value): return cls
            copy = make
        class Derived(Codec): pass
        x = Codec()
        a = x.parse("x")
        b = Codec.parse("y", 2)
        c = x.make(1)
        d = Derived.copy(3)
    """)
    assert formal(run, "Codec.parse", "source") == {
        (ids.AtomKind.CONST_STR, "'x'"), (ids.AtomKind.CONST_STR, "'y'")
    }
    assert formal(run, "Codec.parse", "flags") == {
        (ids.AtomKind.CONST_INT, "1"), (ids.AtomKind.CONST_INT, "2")
    }
    assert formal(run, "Codec.make", "cls") == {
        (ids.AtomKind.CLASS, "fixture.Codec"), (ids.AtomKind.CLASS, "fixture.Derived")
    }
    assert formal(run, "Codec.make", "value") == {
        (ids.AtomKind.CONST_INT, "1"), (ids.AtomKind.CONST_INT, "3")
    }


def test_native_protocol_arguments_keep_receiver_at_slot_zero():
    run = _solve("""\
        class Fields:
            def __getitem__(self, key): return key
            def __contains__(self, item): return True
            def __getattr__(self, name): return name
            def __str__(self): return 'x'
            __unicode__ = __str__
            def __iter__(self): return self
        x = Fields()
        a = x[4]
        b = 'value' not in x
        c = x.example
        d = str(x)
        e = x.__unicode__()
        for t in x: pass
    """)
    for hook in ("__getitem__", "__contains__", "__getattr__", "__str__", "__iter__"):
        assert formal(run, "Fields." + hook, "self") == {(ids.AtomKind.INSTANCE, "fixture.Fields")}
    assert formal(run, "Fields.__getitem__", "key") == {(ids.AtomKind.CONST_INT, "4")}
    assert formal(run, "Fields.__contains__", "item") == {(ids.AtomKind.CONST_STR, "'value'")}
    assert formal(run, "Fields.__getattr__", "name") == {(ids.AtomKind.CONST_STR, "'example'")}
    assert {(12, "fixture.Fields.__str__"), (13, "fixture.Fields.__str__")} <= targets(run)


@pytest.mark.parametrize("decorator", ["property", "classmethod", "staticmethod"])
def test_shadowed_descriptor_remains_unproved(decorator):
    run = _solve(f"""\
        def {decorator}(f): return 3
        class Reader:
            @{decorator}
            def read(self): return 1
        value = Reader().read()
    """)
    assert (5, "fixture.Reader.read") not in targets(run)


def test_class_read_of_property_is_not_invocation():
    run = _solve("""\
        class Container:
            @property
            def size(self): return 1
        descriptor = Container.size
    """)
    assert (4, "fixture.Container.size") not in targets(run)
