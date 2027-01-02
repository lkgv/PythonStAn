"""A fresh class decorator has a private, directly installed __new__ function."""

from dataclasses import replace
from functools import partial

import pytest
from tests.soundness import test_fresh_new_v31 as fixture
from tests.soundness.test_fresh_new_v31 import newcase

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.gates import (
    verified_type_new_v31 as verifier,
    witness_publication_v31 as publication,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.global_base.constraints_entries import _entry_site
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

FACTORY = '''import operator
from functools import reduce
__all__ = ('Demo',)
__module__ = __name__
def create(name, base, value):
    def __new__(cls, accessor):
        item = base.__new__(cls, value)
        item.accessor = accessor
        return item
    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return self.accessor(obj)
    return type(name, (base,), {"__new__": __new__, "__get__": __get__})

class Demo:
    """Example"""
    __slots__ = ('data',)
    def __init__(self, data=None):
        self.data = data
    @create('label', str, __name__)
    def __name__(self):
        return self.data
'''
HOST = "items.core.Demo"
TARGET = "items.core.create.<locals>.__new__"


def own(s):
    current = publication.current(s)
    return (
        tuple(r for r in current.certificates if r.family == "FreshDecoratorNew") if current else ()
    )


def lines(edges):
    return {
        e.callsite_line
        for e in edges
        if e.provenance == "Exact"
        and canonical_call_pair(e.caller_scope, e.callee_qualname) == (HOST, TARGET)
    }


def solve(tmp_path, src=FACTORY, **kw):
    return newcase(tmp_path, src=src, package="", **kw)


def test_only_immediate_use(tmp_path):
    out = solve(
        tmp_path,
        FACTORY
        + """
    @create('next', str, __name__)
    def second(self):
        return self.data
""",
    )
    s = out.pt_solver
    (receipt,) = own(s)
    assert receipt.current(s)
    event = receipt.event
    assert event.exact and event.receiver.form == "class"
    assert lines(s.call_edges()) == {21}
    assert lines(CallGraphClient().extract_call_graph(out, current=True)) == {21}
    assert len(receipt.frames) == 1 and len(receipt.allocation) == 3
    assert not s._call_evidence[event.host, event.site].callee_closed
    assert all(i.callee_qualname != TARGET for i in s._calls_by_stmt[event.site])
    inputs = dict(receipt.inputs)
    assert all(not v.v_heur for v in inputs.values())
    assert inputs[event.proof.anchor].omega_open
    assert set(inputs[event.proof.anchor].v_exact) == {event.receiver.ident}
    fields = {
        s._intern.get_slot(i).key_label: v
        for i, v in inputs.items()
        if s._intern.get_slot(i).kind is ids.SlotKind.FIELD_CONST
        and s._intern.get_slot(i).owner_id == event.receiver.ident
    }
    assert fields["__new__"].is_closed_exact()
    (new,) = fields["__new__"].v_exact
    assert s._intern.get_atom(new).qualname == TARGET
    (raw,) = [
        v for i, v in inputs.items() if s._intern.get_slot(i).key_label.startswith("$dec_chain:")
    ]
    assert raw.is_closed_exact()
    (getter,) = raw.v_exact
    assert s._intern.get_atom(getter).qualname == HOST + ".__name__"
    assert any(p is receipt for p, _, _ in s.contracts.supported_calls(s))


def test_tamper_and_revalidation(tmp_path, monkeypatch):
    seen = []
    original = verifier._receipt

    def observe(*args):
        r = original(*args)
        seen.append((args, r))
        return r

    monkeypatch.setattr(verifier, "_receipt", observe)
    s = solve(tmp_path).pt_solver
    ((args, r),) = seen
    assert own(s) == (r,)
    assert lines(s.call_edges()) == {21}
    for place, before in r.inputs:
        with monkeypatch.context() as patch:
            patch.setitem(s._vals, place, Value.bottom())
            if before == Value.bottom():
                continue
            assert not r.current(s)
    for site, _ in r.allocation:
        with monkeypatch.context() as patch:
            patch.delitem(s._calls_by_stmt, site)
            assert not r.current(s)
            assert not lines(s.call_edges())
            with pytest.raises(Refused):
                original(*args)
    for uid, unit in r.identity:
        with monkeypatch.context() as patch:
            patch.setitem(s._scopes, uid, replace(unit))
            assert not r.current(s)
    assert not replace(r, fingerprint=replace(r.fingerprint, tamper_epoch=-1)).current(s)
    token = max(s._cert_index, default=0) + 1
    s.add_base_fact(r.event.proof.anchor, dict(r.inputs)[r.event.proof.anchor], cert_id=token)
    assert not r.current(s)
    s.invalidate_certificate(token)
    assert not own(s) and not lines(s.call_edges())


def test_physical_challenges(tmp_path, monkeypatch):
    seen = []
    original = verifier._receipt

    def observe(*args):
        r = original(*args)
        seen.append((args, r))
        return r

    monkeypatch.setattr(verifier, "_receipt", observe)
    s = solve(tmp_path).pt_solver
    ((args, r),) = seen
    watch = dict(r.inputs)
    anchor = r.event.proof.anchor
    (port,) = watch[anchor].omega_open
    fake = s._intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, r.event.site))
    assert fake != port
    for slot, v in watch.items():
        desc = s._intern.get_slot(slot)
        if desc.kind not in (
            ids.SlotKind.FIELD_CONST,
            ids.SlotKind.TUPLE_IDX,
            ids.SlotKind.CALL_TARGET_ANCHOR,
            ids.SlotKind.CELL,
        ) and not desc.key_label.startswith("$dec_chain:"):
            continue
        with monkeypatch.context() as patch:
            patch.setitem(
                s._vals,
                slot,
                replace(v, omega_open=v.omega_open.union(Value.from_open_port(fake).omega_open)),
            )
            if desc.kind is ids.SlotKind.CELL and not v.v_exact:
                continue
            with pytest.raises(Refused):
                original(*args)
        for atom in v.v_exact:
            with monkeypatch.context() as patch:
                patch.setitem(s._vals, slot, replace(v, v_heur=Value.from_exact_atom(atom).v_exact))
                with pytest.raises(Refused):
                    original(*args)
    assert r.current(s)


def test_refusals(tmp_path):
    def change(a, b):
        assert a in FACTORY
        return FACTORY.replace(a, b, 1)

    cases = [
        change("create('label', str, __name__)", "create('label', int, __name__)"),
        change("class Demo:", "class Demo(metaclass=Sometimes):"),
        change("class Demo:", "@change\nclass Demo:"),
        change("class Demo:", "str=alternate\nclass Demo:"),
        change("class Demo:", "type=alternate\nclass Demo:"),
        change("class Demo:", "from builtins import str\nclass Demo:"),
        change("class Demo:", "__builtins__={}\nclass Demo:"),
        change("class Demo:", "create=alternate\nclass Demo:"),
        change("class Demo:", "globals()['type']=alternate\nclass Demo:"),
        change("    @create", "    trigger()\n    @create"),
        change("    @create", "    @alternate\n    @create"),
        change("    @create", "    @create('other',str,__name__)\n    @create"),
        change("    @create", "    str=alternate\n    @create"),
        change("    @create", "    __name__=alternate\n    @create"),
        change("    @create", "    @create(*packet)\n    @create"),
        change("create('label', str, __name__)", "create(*packet)"),
        change("create('label', str, __name__)", "create('label',str,value=__name__)"),
        change("create('label', str, __name__)", "create('label',str,__name__,1)"),
        change("cls, accessor", "cls, accessor, missing"),
        change('{"__new__": __new__', '{"__new__": __get__'),
        change("    return type(", "    leak(__new__)\n    return type("),
        change("    return type(", "    return other("),
        change("    return type(", "    result=type(").replace(
            "\n\nclass Demo:", "\n    result.__new__ = other\n    return result\n\nclass Demo:"
        ),
        change("    def __new__", "    @alternate\n    def __new__"),
        change("    def __new__", "    if False: return None\n    def __new__"),
        change("    def __name__(self):", "    def __name__(self,a=effect()):"),
        change("    def __name__(self):", "    def __name__(self)->effect():"),
        change("    def __name__(self):", "    async def __name__(self):"),
        change("def create(name, base, value):", "def create(name, base, value, missing):"),
        change("    return type(", "    base = alternate\n    return type("),
        change("        item = base.", "        nonlocal base\n        item = base."),
        change("    @create", "    type=untrusted()\n    @create"),
    ]
    imports, host = FACTORY.split("class Demo:")
    cases.extend(
        imports + prefix + "\n    class Demo:" + host.replace("\n", "\n    ")
        for prefix in ("if False:", "if flag:", "for a in many:", "def dormant():")
    )
    extra = {f"challenge{i}": src for i, src in enumerate(cases)}
    s = solve(tmp_path, "", extra=extra).pt_solver
    assert len(
        [
            u
            for u in s._scopes.values()
            if u.qualname.startswith("challenge") and u.qualname.endswith(".Demo")
        ]
    ) == len(cases)
    assert not own(s)


def test_disabled(tmp_path):
    s = solve(tmp_path, enable=False).pt_solver
    assert not own(s) and not lines(s.call_edges())


def test_only_one_projected_base(tmp_path, monkeypatch):
    seen = []
    original = verifier._receipt

    def observe(*args):
        r = original(*args)
        seen.append((args, r))
        return r

    monkeypatch.setattr(verifier, "_receipt", observe)
    # Exercise the supported external boundary on synthetic code.
    monkeypatch.setattr(
        fixture,
        "PointerAnalysisOptions",
        partial(fixture.PointerAnalysisOptions, external_library_callers=True),
    )
    fixture_src = FACTORY.replace("('Demo',)", "('Demo', 'create')")
    s = solve(tmp_path, fixture_src).pt_solver
    ((args, r),) = seen
    base = s._intern._slot_map[ids.make_field_slot_desc(r.event.receiver.ident, "__bases__")]
    inputs = dict(r.inputs)
    slots = [
        i
        for i, v in inputs.items()
        if v == inputs[base]
        and s._intern.get_slot(i).kind
        in {ids.SlotKind.CELL, ids.SlotKind.TUPLE_IDX, ids.SlotKind.FIELD_CONST}
    ]
    assert len(slots) == 4
    origin = next(
        i
        for i, v in inputs.items()
        if v.v_exact == inputs[base].v_exact and s._intern.get_slot(i).key_label == "str"
    )

    def project(port):
        for i in slots:
            monkeypatch.setitem(
                s._vals, i, replace(inputs[i], omega_open=Value.from_open_port(port).omega_open)
            )

    factory = r.frames[0][0]
    assert factory in s.open_library_scopes
    (port,) = inputs[base].omega_open
    assert s._intern.get_port(port) == ids.OpenBoundaryPort(
        ids.OpenPortKind.EXTERNAL_CALLER, _entry_site(factory)
    )
    assert inputs[origin].is_closed_exact() and r.current(s)
    formal = next(
        k
        for k in inputs
        if s._intern.get_slot(k) == ids.SlotDescriptor(ids.SlotKind.PARAM, factory, "name")
    )
    assert inputs[formal].omega_open == inputs[base].omega_open
    with monkeypatch.context() as patch:
        patch.setitem(
            s._vals, formal, replace(inputs[formal], omega_open=Value.bottom().omega_open)
        )
        assert not r.current(s)
        with pytest.raises(Refused):
            original(*args)
    counts = s._intern.slot_count(), s._intern.atom_count()
    fresh = original(*args)
    assert fresh.current(s) and fresh.event == r.event
    assert all(tuple(dict(fresh.inputs)[i].omega_open) == (port,) for i in slots)
    assert (s._intern.slot_count(), s._intern.atom_count()) == counts
    with monkeypatch.context() as patch:
        patch.setitem(s._vals, origin, Value.from_open_port(port))
        with pytest.raises(Refused):
            original(*args)
    other = s._intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_CALLER, _entry_site(r.event.host))
    )
    slots.append(formal)
    project(other)
    with pytest.raises(Refused):
        original(*args)
