"""Model native suspension, generator resumption, and asynchronous hook calls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import (
    ScopeId,
)
from pythonstan.tcb_core.global_base.call_bind_processor import (
    CallBindingError,
)
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConstraintKind,
    InclusionConstraint,
)
from pythonstan.tcb_core.global_base.container_iter_processor import (
    SuspensionKind,
)
from pythonstan.tcb_core.global_base.solver_heap_containers import (
    _ASYNC_GENERATOR_HOOKS,
    _single_closed_atom,
)
from pythonstan.tcb_core.ir_nodes import (
    IRScopeUnit,
    ParamSigSpec,
    ScopeKind,
)
from pythonstan.tcb_core.lattice import product_lattice as lattice
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    SlotId,
    make_anchor_slot_desc,
    make_call_target_slot_desc,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver


_Value = lattice.ProductLatticeVal
_BOTTOM = lattice.ProductLatticeVal.bottom()
_EXACT = lattice.ProductLatticeVal.from_exact_atom


_ASYNC_GENERATOR = SuspensionKind.ASYNC_GENERATOR.value[1]


_ASYNC_GENERATOR_ADVANCE = "builtins.async_generator_asend"


_ASYNC_GENERATOR_METHODS = frozenset(
    f"{_ASYNC_GENERATOR}.{hook}" for hook in _ASYNC_GENERATOR_HOOKS
)


def _call_provenance(value: _Value, exact: bool) -> _Value:
    return value if exact else _Value(v_heur=value.all_known_atoms(), omega_open=value.omega_open)


@dataclass(frozen=True, slots=True)
class _CallTransfer:
    value: _Value
    producers: tuple[SlotId, ...] = ()
    callee_resolved: bool = True
    opaque_effect: bool = False
    binding_errors: frozenset[CallBindingError] = frozenset()
    no_normal_flow: bool = False


@dataclass(frozen=True, slots=True)
class _GeneratorContext:
    scope: ScopeId
    generator: AtomId


def _suspend_call(
    self: IncrementalPointsToSolver, item: InclusionConstraint, target: IRScopeUnit, kind: SuspensionKind, wrapped: bool
) -> _Value:
    site, name = item.stmt_id, target.qualname
    generator = self._containers.make_call_result(site, name, kind)
    generator_id = AtomId(next(iter(generator.v_exact)))
    if kind is SuspensionKind.GENERATOR:
        self._generator_bodies[generator_id] = target.scope_id
    elif kind is SuspensionKind.ASYNC_GENERATOR:
        self._native_async_generators.add(generator_id)
    if not wrapped:
        return generator
    manager = self._containers.make_call_result(site, name, SuspensionKind.CONTEXT_MANAGER)
    manager_id = AtomId(next(iter(manager.v_exact)))
    self._generator_contexts[manager_id] = _GeneratorContext(target.scope_id, generator_id)
    return manager


def _allocate_generator_expression(self: IncrementalPointsToSolver, item: InclusionConstraint) -> None:
    """Publish the allocation while leaving the implicit iterator unbound until resume."""
    body = self._scopes.get(item.generator_body) if item.generator_body is not None else None
    opened = self._open(item.stmt_id)
    signature = ParamSigSpec((".0",), (), None, (), None, ())
    if (
        body is None
        or not body.is_comprehension
        or (body.parent_scope_id, body.kind) != (item.scope_id, ScopeKind.FUNCTION)
        or body.param_sig != signature
    ):
        self._derive(item.dst_slot, opened, item.src_slot)
        return
    match item.pos_arg_slots:
        case [(iterator, False)] if not item.kw_arg_slots:
            source = self._slot(iterator)
            if source == _BOTTOM:
                return
            result = self._suspend_call(item, body, SuspensionKind.GENERATOR, False)
            generator = AtomId(next(iter(result.v_exact)))
            self._generator_expression_inputs[generator] = iterator
            self._derive(item.dst_slot, result.join(opened, self._norm), iterator)


def _resume_builtin_generator_expression(
    self: IncrementalPointsToSolver, item: InclusionConstraint, desc: AtomDescriptor
) -> None:
    if desc.qualname not in ("builtins.sorted", "builtins.next") or item.kw_arg_slots:
        return
    if not self._sole_canonical_builtin(item.src_slot, desc):
        return
    match item.pos_arg_slots:
        case [(source, False)]:
            self._resume_generator_expressions(item, source)
        case [(source, False), (_, False)] if desc.qualname == "builtins.next":
            self._resume_generator_expressions(item, source)


def _resume_generator_expressions(self: IncrementalPointsToSolver, item: InclusionConstraint, source: SlotId) -> None:
    for atom in map(AtomId, self._slot(source).v_exact):
        iterator = self._generator_expression_inputs.get(atom)
        if iterator is None:
            continue
        self._resume_generator_expression(item, source, atom, iterator)


def _resume_generator_expression(
    self: IncrementalPointsToSolver, item: InclusionConstraint, source: SlotId, atom: AtomId, iterator: SlotId,
) -> None:
    body = self._scopes[self._generator_bodies[atom]]
    birth = self._intern.get_atom(atom).alloc_stmt_id
    origin = self._generator_empty_sources.get(birth) if birth is not None else None
    iterable = None
    if origin is not None:
        scope, name = origin
        iterable = self._variable(self._scopes[scope], name)
    parameter = self._variable(body, ".0")
    captured = self._slot(iterator)
    self._derive(parameter, captured, iterator, source, item.src_slot, iterable)
    self._record_call(item, body.qualname, bool(captured.v_exact))
    # An empty native iterator still enters the frame, then takes the
    # StopIteration exit before any loop body statement can run.
    if iterable is not None and self._closed_empty_tuple(iterable):
        return
    if body.scope_id not in self._resumed_generator_expressions:
        self._resumed_generator_expressions.add(body.scope_id)
        self._context_progress = True


def _closed_empty_tuple(self: IncrementalPointsToSolver, iterable: SlotId) -> bool:
    owner = _single_closed_atom(self._slot(iterable))
    return owner is not None and self._tuple_layouts.get(owner) == ()


def _depend_on_generator_entry(self: IncrementalPointsToSolver, item: InclusionConstraint) -> None:
    # A call without operands can still feed a yield that depends on resumption.
    if (
        item.kind is ConstraintKind.CALL
        and item.dst_slot is not None
        and item.scope_id in self._deferred_generator_expressions
    ):
        body = self._scopes[item.scope_id]
        self._add_dependency(self._variable(body, ".0"), item.dst_slot)


def _native_async_generator_call(
    self: IncrementalPointsToSolver, item: InclusionConstraint, desc: AtomDescriptor, member: str
) -> _CallTransfer | None:
    owner = desc.receiver_atom
    if owner is None or owner not in self._native_async_generators:
        return None
    if item.pos_arg_slots or item.kw_arg_slots or item.synthetic_entry:
        return None
    if desc != AtomDescriptor(AtomKind.BUILTIN_FUNC, desc.qualname, receiver_atom=owner):
        return None
    if item.member_name is None and (item.scope_id, item.stmt_id) in self._explicit_calls:
        producers = self._native_method_producers(item, desc, owner, member)
    else:
        producers = self._async_hook_producers(item, owner, member)
    if producers is None:
        return None
    result = _EXACT(owner)
    if member == "__anext__":
        advance = AtomDescriptor(
            AtomKind.INSTANCE,
            _ASYNC_GENERATOR_ADVANCE,
            item.stmt_id,
            _ASYNC_GENERATOR_ADVANCE,
            receiver_atom=owner,
        )
        result = _EXACT(self._intern.intern_atom(advance))
    inherited = _Value(omega_open=self._slot(item.src_slot).omega_open)
    return _CallTransfer(
        result.join(inherited, self._norm), producers, opaque_effect=bool(inherited.omega_open)
    )


def _async_hook_producers(
    self: IncrementalPointsToSolver, item: InclusionConstraint, owner: AtomId, hook: str
) -> tuple[SlotId, SlotId] | None:
    receiver = self._native_async_iteration_operand(item, hook)
    anchor = item.src_slot
    result = self._intern.intern_slot(make_anchor_slot_desc(item.stmt_id))
    if (
        receiver is None
        or anchor is None
        or item.generator_body is not None
        or item.dst_slot != result
        or item.anchor_slot != result
        or self._intern.get_slot(anchor) != make_call_target_slot_desc(item.stmt_id)
        or not self._has_exact_alternative(receiver, owner)
        or receiver not in self.incoming_producers(anchor)
    ):
        return None
    stmt = self._async_iteration_sites[item.scope_id, item.stmt_id]
    target = self._variable(self._scopes[item.scope_id], stmt.target)
    copy_targets = {
        edge.dst for edge in self._out_edges.get(result, ()) if edge.cert_id is None
    }
    if copy_targets != {target}:
        return None
    return anchor, receiver
