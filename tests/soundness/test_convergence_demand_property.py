"""A super initializer transfers one real argument to one revocable field use."""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.soundness.test_convergence_demand_v31 import index, solve
from tests.soundness.test_initialized_member import CACHED
from tests.soundness.test_property_call import position
from tests.soundness.test_verified_dispatch import report

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_property_v31 as demand,
    property_call_v31 as calls,
    property_guard_v31 as guard,
    witness_publication_v31 as publication,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as Kind, ContractQuery

SOURCE = (
    CACHED.replace("return self._part", "out = self._part\n        return out")
    .replace(
        "class Cabinet:\n    def __init__(self):\n        self._part = Speaker()",
        """class Base:
    def __init__(self, value):
        self._part = value

class Cabinet(Base):
    def __init__(self, item):
        super().__init__(item)""",
    )
    .replace("Cabinet().listen()", "Cabinet(Speaker()).listen()")
)
CALLER = "app.Cabinet.listen"
CTOR = "app.Cabinet.__init__"
BASE = "app.Base.__init__"
TARGET = "app.Speaker.tune"
DELEGATE = "super().__init__(item)"
ENTRY = "Cabinet(Speaker()).listen()"
CHILD = SOURCE.replace(
    "class Speaker:", "class Speaker:\n    def __init__(self):\n        self.channel = 0"
)


def query(src, target=TARGET):
    return ContractQuery(CALLER, Kind.PROPERTY, ".".join(map(str, position(src))), (target,))


def owned(out):
    return [v for v in out.pt_solver.contracts.owned.values() if "Super" in v.write.family]


def run(path, source=SOURCE):
    return solve(path, source, enumerate_property_calls=True)


def verify(out, src, family):
    s = out.pt_solver
    (cert,) = owned(out)
    w = cert.write
    assert w.family == family and w.inputs_current(s)
    assert w.open_dispatch and not w.narrow and not w.use_only
    (link,) = w.uses
    assert all(not v.v_heur for _, v in w.inputs)
    assert link.anchor not in dict(w.inputs)
    assert s.get_slot_val(link.anchor).omega_open and s.get_slot_val(w.slot).omega_open
    assert s._intern.get_atom(link.target).receiver_atom == link.source
    assert s._intern.get_atom(link.target).qualname == TARGET
    assert s._intern.get_atom(link.source).class_qualname == "app.Speaker"
    raw, client, links = report(out)
    assert (CALLER, TARGET, position(src)[0]) in raw & client
    assert any(
        i == cert.ident and site == link.site and e.callee_qualname == TARGET
        for i, site, e in links
    )
    return cert


def test_inputs_belong_to_the_consumer_and_actual_constructor(tmp_path):
    out = run(tmp_path)
    cert = verify(out, SOURCE, "EnumeratedSuperCachedInvocation")
    w, s = cert.write, out.pt_solver
    assert w.entry is None and len(w.prerequisites) == 2
    actual = {s._scopes[uid].qualname: (uid, bit, site) for uid, bit, site in w.prerequisites}
    assert actual.keys() == {CTOR, CALLER}
    assert all(bit == -1 and site >= 0 for _, bit, site in w.prerequisites)
    ctor, bit, _ = actual[CTOR]
    assert not replace(w, prerequisites=((ctor, bit, actual[CALLER][2]),)).frame_current(s)
    watched = [s._intern.get_slot(slot) for slot, _ in w.inputs]
    assert ids.SlotDescriptor(ids.SlotKind.PARAM, ctor, "item") in watched
    assert ids.SlotDescriptor(ids.SlotKind.PARAM, actual[CALLER][0], "self") in watched
    assert all(ids.make_call_target_slot_desc(site) in watched for _, _, site in w.prerequisites)
    # The native proxy can remain heuristic. Neither its result nor the
    # base frame nor the heap value is an input to the positive write.
    base = next(u for u in s._scopes.values() if u.qualname == BASE)
    key = ids.SlotDescriptor(ids.SlotKind.PARAM, base.scope_id, "value")
    assert s.get_slot_val(s._intern._slot_map[key]).v_heur
    assert key not in watched
    assert not any(
        slot.kind is ids.SlotKind.FIELD_CONST and slot.key_label == "_part" for slot in watched
    )
    s.invalidate_certificate(cert.ident)
    assert not owned(out) and publication.current(s) is None
    raw, client, _ = report(out)
    assert (CALLER, TARGET, position(SOURCE)[0]) not in raw | client


@pytest.mark.parametrize("where", ["item", "consumer", "child", "super"])
def test_changed_argument_or_route_retires_the_whole_write(tmp_path, where):
    out = run(tmp_path, CHILD)
    cert = verify(out, CHILD, "EnumeratedSuperCachedInvocation")
    s, w = out.pt_solver, cert.write
    ids_by_name = {u.qualname: u.scope_id for u in s._scopes.values()}
    assert {s._scopes[k].qualname for k, _, _ in w.prerequisites} == {
        CTOR,
        CALLER,
        "app.Speaker.__init__",
    }
    key = {
        "item": ids.SlotDescriptor(ids.SlotKind.PARAM, ids_by_name[CTOR], "item"),
        "consumer": ids.SlotDescriptor(ids.SlotKind.PARAM, ids_by_name[CALLER], "self"),
        "child": ids.SlotDescriptor(
            ids.SlotKind.PARAM, ids_by_name["app.Speaker.__init__"], "self"
        ),
        "super": ids.make_var_slot_desc(ids_by_name["app"], "super"),
    }[where]
    slot = s._intern._slot_map[key]
    assert slot in dict(w.inputs)
    s.add_base_fact(slot, Value(v_heur=Value.from_exact_atom(ids.TRUE_ATOM_ID).v_exact))
    assert not w.inputs_current(s)
    s.solve_to_fixpoint()
    assert not owned(out) and publication.current(s) is None
    raw, client, _ = report(out)
    assert (CALLER, TARGET, position(CHILD)[0]) not in raw | client
    ctx = index(out, CHILD)
    unit = ctx.signed(CALLER)
    call = next(st for st in unit.stmts if isinstance(st, ir.IRCallStmt))
    with guard.sweep(ctx), pytest.raises(Refused):
        demand.verify(ctx, unit, call, (), *calls._shape(ctx, unit, call))


@pytest.mark.parametrize(
    "src,kind",
    [
        (SOURCE, "Cached"),
        (SOURCE.replace("@cached_property", "@property"), "Property"),
        (SOURCE.replace("self.part.tune", "self._part.tune"), "Field"),
        (SOURCE.replace("super()", "super(Cabinet, self)"), "Cached"),
        (SOURCE.replace(DELEGATE, "super().__init__(value=item)"), "Cached"),
        (SOURCE.replace(", item):", ", *item):").replace("(item)", "(*item)"), "Cached"),
        (
            SOURCE.replace(", item):", ", **item):")
            .replace("(item)", "(**item)")
            .replace("Cabinet(Speaker())", "Cabinet(value=Speaker())"),
            "Cached",
        ),
        (SOURCE.replace(ENTRY, "Cabinet(1)\n" + ENTRY), "Cached"),
    ],
)
def test_physical_receiver_through_signed_delegation(tmp_path, src, kind):
    verify(run(tmp_path, src), src, "EnumeratedSuper" + kind + "Invocation")


def test_requested_and_enumerated_only_after_ordinary_refusal(tmp_path):
    before = solve(tmp_path, SOURCE, enabled=False, enumerate_property_calls=True)
    assert not owned(before)
    raw, client, _ = report(before)
    assert (CALLER, TARGET, position(SOURCE)[0]) not in raw | client
    assert not owned(solve(tmp_path, SOURCE))
    assert not owned(solve(tmp_path, SOURCE, queries=(query(SOURCE, "app.Other.tune"),)))
    guided = solve(tmp_path, SOURCE, queries=(query(SOURCE),))
    verify(guided, SOURCE, "RequestedSuperCachedInvocation")


@pytest.mark.parametrize(
    "source",
    [
        SOURCE.replace(ENTRY, ""),
        SOURCE.replace(ENTRY, "Cabinet(Speaker())"),
        SOURCE.replace(ENTRY, "obj=Cabinet(Speaker())\nBase.__init__(obj, 1)\nobj.listen()"),
        SOURCE.replace(ENTRY, "Cabinet(1).listen()\nCabinet(Speaker())"),
        SOURCE.replace(ENTRY, "Cabinet(Speaker()).listen(1)"),
        SOURCE.replace("super()", "super(Base, self)"),
        SOURCE.replace("super()", "super(Cabinet, item)"),
        SOURCE.replace(DELEGATE, "if item: " + DELEGATE),
        SOURCE.replace(DELEGATE, "super().__init__()"),
        SOURCE.replace(DELEGATE, "super().__init__(item, value=item)"),
        SOURCE.replace(DELEGATE, DELEGATE + "\n        " + DELEGATE),
        SOURCE.replace(DELEGATE, "item = None\n        " + DELEGATE),
        SOURCE.replace("self._part = value", "if value: self._part = value"),
        SOURCE.replace("self._part = value", "self._part = value\n        raise ValueError()"),
        SOURCE.replace("self._part = value", "self._part = transform(value)"),
        SOURCE.replace("self.power = True", "self._part = Speaker()"),
        SOURCE.replace("self.power = True", "self.part = Speaker()"),
        SOURCE.replace("self.power = True", "self.__init__(1)"),
        SOURCE.replace("self.power = True", "setattr(self, '_part', other)"),
        SOURCE.replace("self.power = True", "self._part.tune = other"),
        SOURCE.replace("self.power = True", "del self._part"),
        SOURCE.replace("self.power = True", "self.__dict__['_part'] = other"),
        SOURCE.replace("def tune(self, channel)", "def tune(self)"),
        SOURCE.replace("return out", "return transform(out)"),
        SOURCE.replace("class Base:", "super = fake\nclass Base:"),
        SOURCE.replace("class Base:", "class Base:\n    _part = other"),
        SOURCE.replace("        self.power = True\n", ""),
        SOURCE.replace("class Speaker:", "class Speaker:\n    def __init__(self): pass"),
    ],
)
def test_no_foreign_speculative_or_interfering_transfer(tmp_path, source):
    assert not owned(run(tmp_path, source))
