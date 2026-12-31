"""Native descriptor reads, protocol invocations and their producer dependencies."""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.global_base.descriptor_plan import Member
from pythonstan.tcb_core.global_base.oop_mro_processor import compute_c3_mro
from pythonstan.tcb_core.global_base.solver_calls_async import _call_provenance
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor, AtomId, AtomKind, SlotDescriptor, SlotId, SlotKind,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Engine


@lru_cache(maxsize=4096)
def _linearize(
    current: AtomId, edges: tuple[tuple[AtomId, tuple[AtomId, ...]], ...],
) -> tuple[tuple[AtomId, ...], bool]:
    """Pure C3 result. Keys contain the entire ordered graph, never live class data."""
    return compute_c3_mro(current, dict(edges))


def runtime_name(desc: AtomDescriptor) -> str | None:
    if desc.kind is AtomKind.CLASS:
        return desc.qualname
    if desc.kind in (AtomKind.INSTANCE, AtomKind.CLASS_REP):
        return desc.class_qualname
    return None


def _class(s: Engine, name: str) -> AtomId:
    return s._intern.intern_atom(AtomDescriptor(AtomKind.CLASS, name))


def lookup(s: Engine, cls: str, name: str, dst: SlotId | None = None) -> Member | None:
    index = s._descriptors
    if not index.may_inherit(cls, name):
        return index.direct(cls, name)
    current = _class(s, cls)
    bases, src = s._class_graph(current)
    if dst is not None:
        for slot in src:
            s._add_dependency(slot, dst)
    order, opened = _linearize(current, tuple(bases.items()))
    if opened:
        return None
    for atom in order[1:]:
        parent = s._intern.get_atom(atom).qualname
        if parent not in index.writes or name in index.writes[parent]:
            return index.direct(parent, name)
    return None


def _inherited_field(s: Engine, cls: str, name: str, dst: SlotId | None) -> bool:
    """A non-callable member in the class search path also defeats a missing-name proof."""
    index = s._descriptors
    if cls not in index.inherited or name not in index.labels:
        return False
    current = _class(s, cls)
    bases, src = s._class_graph(current)
    if dst is not None:
        for slot in src:
            s._add_dependency(slot, dst)
    order, opened = _linearize(current, tuple(bases.items()))
    if opened:
        return False
    return any(name in index.writes.get(s._intern.get_atom(c).qualname, ()) for c in order[1:])


def _receiver(s: Engine, decl: Member, owner: AtomId) -> AtomId | None:
    desc = s._intern.get_atom(owner)
    if not decl.implicit_receiver(desc.kind is AtomKind.CLASS):
        return None
    if decl.binding == "classmethod":
        return _class(s, runtime_name(desc) or decl.owner)
    return owner


def method(s: Engine, decl: Member, owner: AtomId, site: StmtId) -> Value:
    name = decl.target.qualname
    if decl.binding == "unknown":
        return s._open(site)
    if decl.binding == "property":
        if s._intern.get_atom(owner).kind is not AtomKind.CLASS:
            return s._open(site)
        identity = AtomDescriptor(AtomKind.PROPERTY_DESC, name)
    else:
        receiver = _receiver(s, decl, owner)
        kind = AtomKind.FUNCTION if receiver is None else AtomKind.BOUND_METHOD
        identity = AtomDescriptor(kind, name, receiver_atom=receiver)
    return Value.from_exact_atom(s._intern.intern_atom(identity))


def invoke(
    s: Engine, item: InclusionConstraint, owner: AtomId, decl: Member,
    arguments: tuple[SlotId, ...], *, exact: bool, final: bool = False,
) -> Value:
    """Create a fresh argument vector. An outer call never donates its arguments."""
    if decl.binding == "unknown":
        return s._open(item.stmt_id)
    call = replace(
        item, kind=ConstraintKind.CALL, pos_arg_slots=tuple((slot, False) for slot in arguments),
        kw_arg_slots=(), member_name=None, index_slot=None, generator_body=None,
    )
    exact = exact and not s._frames.conditional(item)
    recv = _receiver(s, decl, owner)
    transfer = s._dispatch_function(
        call, decl.target, recv, final=final, exact=exact, producers=arguments
    )
    if transfer.no_normal_flow:
        return s._open(item.stmt_id)
    s._record_call(call, decl.target.qualname, exact)
    if item.dst_slot is not None:
        for source in (*transfer.producers, *arguments):
            s._add_dependency(source, item.dst_slot)
    s._implicit_targets.add(decl.target.scope_id)
    return _call_provenance(transfer.value, exact)


def attribute(
    s: Engine, item: InclusionConstraint, owner: AtomId, key: str, exact: bool,
) -> Value | None:
    desc = s._intern.get_atom(owner)
    cls = runtime_name(desc)
    if cls not in s._descriptors.methods or cls is None:
        return None
    decl = lookup(s, cls, key, item.dst_slot)
    if decl is not None:
        if decl.binding == "property" and desc.kind is not AtomKind.CLASS:
            return invoke(s, item, owner, decl, (), exact=exact)
        return method(s, decl, owner, item.stmt_id)
    if desc.kind is AtomKind.CLASS or key in s._descriptors.writes[cls]:
        return None
    hook = lookup(s, cls, "__getattr__", item.dst_slot)
    if hook is None or hook.binding != "method" or _inherited_field(s, cls, key, item.dst_slot):
        return None
    # The field may exist on some paths. Only the missing-field branch calls the hook.
    desc_name = SlotDescriptor(SlotKind.VAR, item.scope_id, f"$attribute_name_{item.stmt_id}")
    arg = s._intern.intern_slot(desc_name)
    label = s._intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, repr(key), const_val=key))
    s._derive(arg, Value.from_exact_atom(label), item.src_slot)
    branch = invoke(s, item, owner, hook, (arg,), exact=exact)
    return branch.join(s._open(item.stmt_id), s._norm)


def subscript(s: Engine, item: InclusionConstraint, owner: AtomId, exact: bool) -> Value:
    cls = runtime_name(s._intern.get_atom(owner))
    if cls not in s._descriptors.methods or cls is None or item.index_slot is None:
        return Value.bottom()
    name = "__class_getitem__" if s._intern.get_atom(owner).kind is AtomKind.CLASS else "__getitem__"
    decl = lookup(s, cls, name, item.dst_slot)
    if decl is None or decl.binding == "property":
        return Value.bottom()
    return invoke(s, item, owner, decl, (item.index_slot,), exact=exact)


def _alternatives(
    s: Engine, cls: str, key: str, dst: SlotId | None,
) -> tuple[Member, ...]:
    """Find branch definitions even behind an opaque parent. Caller keeps the port open."""
    index = s._descriptors
    if s._plan is None or not index.alternatives or key not in index.hooks:
        return ()
    if key in index.writes.get(cls, ()):
        return index.alternatives.get(cls, {}).get(key, ())
    if not index.may_inherit(cls, key):
        return ()
    current = _class(s, cls)
    bases, sources = s._class_graph(current)
    if dst is not None:
        for slot in sources:
            s._add_dependency(slot, dst)
    order, opened = _linearize(current, tuple(bases.items()))
    if opened:
        return ()
    for atom in order[1:]:
        parent = s._intern.get_atom(atom).qualname
        if key in index.writes.get(parent, ()):
            return index.alternatives.get(parent, {}).get(key, ())
    return ()


def _conditional_builtin(
    s: Engine, call: InclusionConstraint, atom: AtomId, cls: str, op: str,
) -> Value:
    # Use each actual child scope ID. Equal qualified names do not identify a body.
    branches = _alternatives(s, cls, op, call.dst_slot)
    if not branches:
        return Value.bottom()
    value = s._open(call.stmt_id)
    for member in branches:
        output = invoke(s, call, atom, member, (), exact=False)
        value = value.join(output, s._norm)
    return value


def _protocol_operand(item: InclusionConstraint, pos: tuple[SlotId, ...]) -> bool:
    return len(pos) == 1 and not item.kw_arg_slots and not any(star for _, star in item.pos_arg_slots)


def builtin(s: Engine, item: InclusionConstraint, func: str, pos: tuple[SlotId, ...], exact: bool) -> Value:
    if not _protocol_operand(item, pos):
        return Value.bottom()
    op = {"builtins.str": "__str__", "builtins.iter": "__iter__"}.get(func)
    if op is None:
        return Value.bottom()
    receiver = s._slot(pos[0])
    value = Value.bottom()
    for atom in map(AtomId, receiver.all_known_atoms()):
        desc = s._intern.get_atom(atom)
        if desc.kind is not AtomKind.INSTANCE or not desc.class_qualname:
            continue
        decl = lookup(s, desc.class_qualname, op, item.dst_slot)
        call = replace(item, src_slot=pos[0])
        if decl is None or decl.binding == "unknown":
            result = _conditional_builtin(s, call, atom, desc.class_qualname, op)
        elif decl.binding == "property":
            continue
        else:
            result = invoke(s, call, atom, decl, (), exact=exact and receiver.v_exact.contains(atom))
        value = value.join(result, s._norm)
    return value
