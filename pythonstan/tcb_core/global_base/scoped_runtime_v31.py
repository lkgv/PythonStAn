"""Owned private class operands and native constructor execution.

The settlement gate replays the concrete proof before installing a write.
No proposal supplies an executable layout policy. Both private layouts below
delegate to the native solver and check the issued immutable operands.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from pythonstan.tcb_core.global_base import solver_constructors_oop as native
from pythonstan.tcb_core.global_base.constraints_stmts import InclusionConstraint
from pythonstan.tcb_core.global_base.contract_records_v31 import Write
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

FAMILY = "ScopedRegistryConstructor"
DIRECT = "ScopedDirectConstructor"
FAMILIES = frozenset((FAMILY, DIRECT))
_PREFIX = -3931


@dataclass(frozen=True, slots=True)
class Scoped(Write):
    proof: object = None
    returned: InclusionConstraint | None = None

    def inputs_current(self, s):
        if not Write.inputs_current(self, s):
            return False
        private = s._slot(self.slot)
        caller = s._slot(self.proof.destination)
        if caller.v_heur or not caller.omega_open or private.v_heur:
            return False
        if self.slot in s.contracts.by_slot:
            if not private.omega_open or private.v_exact != self.exact.v_exact:
                return False
            p = self.proof
            # An issued constructor must keep an actual native result at its
            # designated caller, not merely a class edge with an open result.
            return any(
                s._constructed_instances.get(i) == p.child
                and s._intern.get_atom(i).alloc_stmt_id == p.construct
                and s._intern.get_context(s._intern.get_atom(i).heap_context_id) == _token(p)
                for i in caller.v_exact
            )
        return private == Value.bottom()


def _token(p):
    return (_PREFIX, p.construct, p.invocation, p.holder_site, p.child)


def reserved(s, slot):
    if slot is None:
        return False
    version = s._intern.get_slot(slot).version_tag
    return bool(version and version[0] == _PREFIX)


def _direct_layouts(s, proof):
    return Layouts(s, proof) if proof.aliases else s


@dataclass(frozen=True, slots=True)
class Active:
    s: object
    cert: int
    item: InclusionConstraint
    write: Scoped


def add(store, s, w):
    """Called after the ordinary owner and exact existing CLASS fact are installed."""
    cert = store.by_slot[w.slot]
    p = w.proof
    s.add_base_fact(w.slot, s._open(p.construct), cert)
    s.add_base_fact(p.destination, s._open(p.invocation), cert)
    # No coarse producer is copied, suspended, or replaced. A new native CALL is
    # evaluated at the original source statement with a private CLASS and heap.
    item = replace(w.returned, src_slot=w.slot, dst_slot=p.destination, anchor_slot=p.destination)
    if not hasattr(store, "_scoped_calls"):
        store._scoped_calls = {}
    assert w.slot not in store._scoped_calls
    store._scoped_calls[w.slot] = Active(s, cert, item, w)
    s._dynamic.append(item)
    store.count("scoped_native_calls")


def release(store, cert):
    """Detach the owned transfer *before* DRed revisits dependent slots."""
    owner = store.owned.get(cert)
    if not owner or type(owner.write) is not Scoped:
        return
    active = store._scoped_calls.pop(owner.write.slot)
    assert active.cert == cert
    native_calls = active.s._dynamic
    native_calls[:] = [item for item in native_calls if item is not active.item]
    store.count("scoped_native_retracted")


def active(s, item):
    current = getattr(s.contracts, "_scoped_calls", {}).get(item.src_slot)
    if type(current) is not Active or current.item is not item or current.s is not s:
        return None
    if s.contracts.by_slot.get(item.src_slot) != current.cert:
        return None
    owner = s.contracts.owned.get(current.cert)
    if owner is None or owner.write is not current.write or type(current.write) is not Scoped:
        return None
    return current


def _layouts(s, p, sources):
    # Only for a replayed registry proof of an ordinary, directly derived class.
    # The sole accepted hook is the literal table registration, not allocation.
    root = s._intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "builtins.object"))
    if len({p.child, p.base, root}) != 3:
        return None
    out = []
    for owner, bases in ((p.child, (p.base,)), (p.base, (root,)), (root, ())):
        layout = s._constructor_layout(owner, bases, sources)
        if layout is None:
            return None
        out.append((owner, layout))
    return tuple(out)


class _ScopedLayouts:
    """Forward every operation except this proof's constructor-only MRO."""

    def __init__(self, s, w):
        self.s = s
        self.write = w

    def __getattr__(self, name):
        return getattr(self.s, name)

    def _register_constructor_layouts(self, planner, cls, sources):
        p = self.write.proof
        if p.child != cls:
            return False
        layouts = _layouts(self.s, p, sources)
        if layouts is None:
            return False
        sources.update(slot for slot, _ in self.write.inputs)
        for owner, layout in layouts:
            planner.register_class(owner, layout)
        return True


def dispatch(s, item, desc, *, final, exact):
    """Delegate allocation, arity, initialization and provenance to the native solver."""
    found = active(s, item)
    assert found and exact and s._intern.get_atom(found.write.proof.child) == desc
    context = s._intern.intern_context(_token(found.write.proof))
    checked = (
        _ScopedLayouts(s, found.write)
        if found.write.family == FAMILY
        else _direct_layouts(s, found.write.proof)
    )
    return native._dispatch_constructor(
        checked, item, desc, final=final, exact=True, heap_context=context
    )


class Layouts:
    """Scope the single exceptional class-body syntax to one native allocation."""

    def __init__(self, s, p):
        self.s = s
        self.records = {(r.scope, r.site): r for r in p.aliases}
        self.inputs = dict(p.inputs)
        self.cls = p.child

    def __getattr__(self, name):
        return getattr(self.s, name)

    def _constructor_initializer(self, owner, stmt, getters, sources):
        alias = self.records.get((owner.scope_id, stmt.stmt_id))
        if alias is None:
            return self.s._constructor_initializer(owner, stmt, getters, sources)
        if (
            stmt.func_var != "property"
            or stmt.target != alias.target
            or stmt.kw_args
            or stmt.pos_args != ((alias.function, False),)
            or not self.s._stable_property_environment(owner)
        ):
            return False
        for slot in (alias.callee, alias.getter):
            if self.s._slot(slot) != self.inputs.get(slot):
                return False
            sources.add(slot)
        return True

    def _constructor_members(self, owner, sources):
        return native._constructor_members(self, owner, sources)

    def _constructor_layout(self, cls, bases, sources):
        if cls != self.cls:
            return self.s._constructor_layout(cls, bases, sources)
        return native._constructor_layout(self, cls, bases, sources)

    def _register_constructor_layouts(self, planner, cls, sources):
        if cls != self.cls:
            return False
        return native._register_constructor_layouts(self, planner, cls, sources)
