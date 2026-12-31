"""Resolve constructor layouts and dispatch verified class hooks."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import EdgeChannel, ScopeId
from pythonstan.tcb_core.global_base.call_bind_processor import CallBindingError
from pythonstan.tcb_core.global_base.constraint_builder import InclusionConstraint
from pythonstan.tcb_core.global_base.constraints_imports import _object_binding_available
from pythonstan.tcb_core.global_base.context_selector import ContextId
from pythonstan.tcb_core.global_base.oop_mro_processor import (
    ClassLayout,
    ConstructorPhase,
    OOPMROProcessor,
)
from pythonstan.tcb_core.global_base.solver_calls_async import _call_provenance, _CallTransfer
from pythonstan.tcb_core.global_base.solver_heap_containers import _single_closed_atom
from pythonstan.tcb_core.ir_nodes import (
    IRCallStmt,
    IRClassDef,
    IRFuncDef,
    IRLoadAttr,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    stmt_write_vars,
)
from pythonstan.tcb_core.lattice import product_lattice as lattice
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SlotId,
    make_call_target_slot_desc,
)
from pythonstan.tcb_core.options import MRODescriptorMode
from pythonstan.utils.immutable_map import ImmutableMap

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver


_Value = lattice.ProductLatticeVal
_BOTTOM = lattice.ProductLatticeVal.bottom()
_EXACT = lattice.ProductLatticeVal.from_exact_atom


_InitializerBinding = tuple[ScopeId, AtomId]


_CONSTRUCTOR_HOOKS = frozenset(("__new__", "__init__"))


_CLASS_MUTATIONS = _CONSTRUCTOR_HOOKS | {"__bases__", "__class__", "__init_subclass__", "*"}


@dataclass(slots=True)
class _ConstructorCall:
    item: InclusionConstraint
    planner: OOPMROProcessor
    final: bool
    exact: bool
    heap_context: ContextId
    sources: set[SlotId] = field(default_factory=set)
    errors: set[CallBindingError] = field(default_factory=set)
    invoked: bool = False
    initializers: list[_InitializerBinding] | None = None


def _admissible_constructor_call(
    self: IncrementalPointsToSolver,
    scope: IRScopeUnit,
    stmt: IRCallStmt,
    property_getters: set[str],
    sources: set[SlotId],
) -> bool:
    if stmt.func_var in ("$opaque_AnnotationSetup", "$opaque_AnnotationStore"):
        return True
    if self._constructor_initializer(scope, stmt, property_getters, sources):
        return True
    return (
        stmt.target is not None
        and stmt.target not in _CONSTRUCTOR_HOOKS
        and stmt.func_var != "property"
        and self._module_constructor_clean(scope)
    )


def _constructor_sites(self: IncrementalPointsToSolver, scope: IRScopeUnit) -> tuple[IRStmt, ...]:
    if self._scopes.get(scope.scope_id) is not scope:
        return tuple(scope.stmts)
    if scope.scope_id not in self._constructor_sites:
        self._constructor_sites[scope.scope_id] = tuple(
            st for st in scope.stmts if isinstance(st, (IRCallStmt, IRFuncDef))
            or not _CONSTRUCTOR_HOOKS.isdisjoint(stmt_write_vars(st))
        )
    return self._constructor_sites[scope.scope_id]


def _constructor_members(
    self: IncrementalPointsToSolver, scope: IRScopeUnit, sources: set[SlotId]
) -> ImmutableMap[str, _Value] | None:
    members: ImmutableMap[str, _Value] = ImmutableMap.empty()
    property_getters: set[str] = set()
    for stmt in _constructor_sites(self, scope):
        if isinstance(stmt, IRFuncDef) and stmt.decorator_vars == ("property",):
            property_getters.add(stmt.target_var)
        if isinstance(stmt, IRCallStmt):
            if _admissible_constructor_call(self, scope, stmt, property_getters, sources):
                continue
            return None
        writes = _CONSTRUCTOR_HOOKS.intersection(stmt_write_vars(stmt))
        if not writes:
            continue
        if len(writes) != 1:
            return None
        (name,) = writes
        hook = self._constructor_hook_atom(stmt)
        if hook is None or members.get(name) is not None:
            return None
        members = members.put(name, _EXACT(hook))
    return members


def _constructor_initializer(
    self: IncrementalPointsToSolver,
    scope: IRScopeUnit,
    stmt: IRCallStmt,
    getters: set[str],
    sources: set[SlotId],
) -> bool:
    if self._constructor_property(scope, stmt, getters, sources):
        assert stmt.target is not None
        getters.discard(stmt.target)
        return True
    return self._constructor_literal_typeerror(scope, stmt, sources)


def _constructor_literal_typeerror(
    self: IncrementalPointsToSolver, scope: IRScopeUnit, stmt: IRCallStmt, sources: set[SlotId]
) -> bool:
    proof = self._literal_typeerror_initializers.get(stmt.stmt_id)
    if proof is None or proof.scope_id != scope.scope_id or self._class_namespace_reflection:
        return False
    return self._live_typeerror_site(proof, sources)


def _live_typeerror_site(
    self: IncrementalPointsToSolver, proof: InclusionConstraint, sources: set[SlotId]
) -> bool:
    callee = proof.src_slot
    if callee is None or proof.kw_arg_slots:
        return False
    match proof.pos_arg_slots:
        case [(argument, False)]:
            sources.update((callee, argument))
            literal = _single_closed_atom(self._slot(argument))
            builtin = self._intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.TypeError"))
            return (
                self._slot(callee) == _EXACT(builtin)
                and literal is not None
                and self._intern.get_atom(literal).kind is AtomKind.CONST_STR
            )
    return False


def _constructor_hook_atom(self: IncrementalPointsToSolver, stmt: IRStmt) -> AtomId | None:
    if not isinstance(stmt, IRFuncDef) or stmt.decorator_vars:
        return None
    target = self._scopes.get(stmt.child_scope_id)
    if target is None or target.scope_id in self._suspending:
        return None
    return self._intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, target.qualname))


def _constructor_property(
    self: IncrementalPointsToSolver,
    scope: IRScopeUnit,
    stmt: IRCallStmt,
    getters: set[str],
    sources: set[SlotId],
) -> bool:
    name = stmt.target
    if name not in getters or name in _CONSTRUCTOR_HOOKS:
        return False
    if stmt.func_var != "property" or stmt.pos_args != ((name, False),) or stmt.kw_args:
        return False
    anchor = self._intern.intern_slot(make_call_target_slot_desc(stmt.stmt_id))
    sources.add(anchor)
    identity = AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.property")
    builtin = self._intern.intern_atom(identity)
    return self._slot(anchor) == _EXACT(builtin) and self._stable_property_environment(scope)


def _module_constructor_clean(self: IncrementalPointsToSolver, scope: IRScopeUnit) -> bool:
    modules = self._sym_index.all_module_qualnames()
    mod = scope.module_qualname
    return (
        mod not in self._property_shadow_modules
        and "builtins" not in modules
        and self._class_has_static_prefix(scope)
        and not self._tamper_indexer.has_escaped_globals(mod)
        and not self._tamper_indexer.has_sys_modules_write(mod)
        and "property" not in self._attribute_writes
    )


def _stable_property_environment(self: IncrementalPointsToSolver, scope: IRScopeUnit) -> bool:
    return _module_constructor_clean(self, scope)


def _class_has_static_prefix(self: IncrementalPointsToSolver, scope: IRScopeUnit) -> bool:
    cur = scope
    visited: set[ScopeId] = set()
    while cur.parent_scope_id is not None and cur.scope_id not in visited:
        visited.add(cur.scope_id)
        parent = self._scopes.get(cur.parent_scope_id)
        if parent is None:
            return False
        found = False
        for stmt in parent.stmts:
            if isinstance(stmt, (IRClassDef, IRFuncDef)) and stmt.child_scope_id == cur.scope_id:
                found = True
                break
            if isinstance(stmt, IRCallStmt) and (
                stmt.func_var in ("exec", "eval") or stmt.target in ("property", "__builtins__")
            ):
                return False
        if not found:
            return False
        cur = parent
    module = self._by_name.get(scope.module_qualname)
    return module is not None and cur.scope_id == module.scope_id


_EXT_BASE_ABSENT_HOOKS = frozenset({"__getattribute__", "__new__", "__get__", "__set__"})


def _constructor_layout(
    self: IncrementalPointsToSolver, cls: AtomId, bases: tuple[AtomId, ...], sources: set[SlotId]
) -> ClassLayout | None:
    desc = self._intern.get_atom(cls)
    if desc.qualname.startswith("$ext_base:"):
        return ClassLayout(
            bases, namespace_open=True, definite_absent_members=_EXT_BASE_ABSENT_HOOKS
        )
    owner = self._by_name.get(desc.qualname)
    if owner is None:
        if desc.qualname == "builtins.object":
            return ClassLayout(bases)
        return ClassLayout(
            bases, namespace_open=True, definite_absent_members=_EXT_BASE_ABSENT_HOOKS
        )
    if (
        desc.qualname == "builtins.object"
        or self._tamper_indexer.has_escaped_globals(owner.module_qualname)
        or self._tamper_indexer.has_sys_modules_write(owner.module_qualname)
        or "__new__" in self._attribute_writes
        or "__init__" in self._attribute_writes
        or "__bases__" in self._attribute_writes
    ):
        return None
    members = self._constructor_members(owner, sources)
    return None if members is None else ClassLayout(bases, members)


def _register_constructor_layouts(
    self: IncrementalPointsToSolver, planner: OOPMROProcessor, cls: AtomId, sources: set[SlotId]
) -> bool:
    graph, base_slots = self._class_graph(cls)
    sources.update(base_slots)
    for owner, bases in graph.items():
        layout = self._constructor_layout(owner, bases, sources)
        if layout is None:
            return False
        planner.register_class(owner, layout)
    return bool(graph)


def _implicit_return(self: IncrementalPointsToSolver, target: IRScopeUnit) -> bool:
    try:
        graph = self._sym_index.get_cfg(target.scope_id)
    except KeyError:
        return False
    explicit = {stmt.stmt_id for stmt in target.stmts if isinstance(stmt, IRReturnStmt)}
    reachable = set(graph.reverse_postorder())
    return any(
        edge.src in reachable and explicit.isdisjoint(graph.get_block(edge.src).stmts)
        for edge in graph.preds(graph.normal_exit_block, EdgeChannel.NORMAL)
    )


def _constructor_arguments_empty(item: InclusionConstraint) -> bool | None:
    if any(not star for _, star in item.pos_arg_slots) or any(
        label is not None for label, _ in item.kw_arg_slots
    ):
        return False
    return None if item.pos_arg_slots or item.kw_arg_slots else True


def _allocate_instance(
    self: IncrementalPointsToSolver, call: _ConstructorCall, owner: AtomId
) -> AtomId:
    name = self._intern.get_atom(owner).qualname
    atom = AtomDescriptor(
        AtomKind.INSTANCE, name, call.item.stmt_id, name, heap_context_id=call.heap_context
    )
    receiver = self._intern.intern_atom(atom)
    self._constructed_instances[receiver] = owner
    call.planner.register_receiver(receiver, owner)
    return receiver


def _forwards_object_new(self: IncrementalPointsToSolver, target: IRScopeUnit) -> bool:
    """Authenticate the straight-line class hook returning object.__new__(cls)."""
    sig = target.param_sig
    if sig is None or not (args := (*sig.posonly_params, *sig.pos_or_kw_params)):
        return False
    match target.stmts:
        case (
            IRLoadAttr(target=fn, base_var="object", attr_name="__new__"),
            IRCallStmt(target=out, func_var=name, pos_args=((actual, False),), kw_args=()),
            IRReturnStmt(value_var=returned),
        ) if fn == name and actual == args[0] and out is not None and out == returned:
            return _authentic_object(self, target)
    return False


def _authentic_object(self: IncrementalPointsToSolver, target: IRScopeUnit) -> bool:
    mod = self._by_name.get(target.module_qualname)
    return (
        mod is not None and "object" in target.global_vars
        and "object" not in target.local_vars and "object" not in target.free_vars
        and "object" not in mod.local_vars
        and not self._mro_module_tampered(mod.qualname)
        and _object_binding_available(tuple(self._scopes.values()))
    )


def _register_new_layouts(
    self: IncrementalPointsToSolver, call: _ConstructorCall, value: _Value
) -> None:
    for receiver in map(AtomId, value.all_known_atoms()):
        runtime = self._constructed_instances.get(receiver)
        if runtime is not None and self._register_constructor_layouts(
            call.planner, runtime, call.sources
        ):
            call.planner.register_receiver(receiver, runtime)


def _activate_constructor(
    self: IncrementalPointsToSolver,
    call: _ConstructorCall,
    hook: AtomId,
    owner: AtomId,
    exact: bool,
    phase: ConstructorPhase,
) -> _Value:
    call.invoked = True
    target = self._by_name[self._intern.get_atom(hook).qualname]
    exact = call.exact and exact
    transfer = self._dispatch_function(
        call.item,
        target,
        owner,
        final=call.final,
        exact=exact,
        producers=tuple(sorted(call.sources)),
        initializing=call if call.final and phase == "__init__" else None,
    )
    call.sources.update(transfer.producers)
    call.errors.update(transfer.binding_errors)
    if transfer.no_normal_flow:
        return _BOTTOM
    self._record_call(call.item, target.qualname, exact)
    value = transfer.value
    if phase == "__new__":
        # Keep every unresolved possibility from the ordinary hook transfer.
        # The allocation belongs to this class call, never a guessed subclass.
        if exact and not transfer.binding_errors and _forwards_object_new(self, target):
            value = value.join(_EXACT(_allocate_instance(self, call, owner)), self._norm)
        _register_new_layouts(self, call, value)
    if self._implicit_return(target):
        value = value.join(_EXACT(NONE_ATOM_ID), self._norm)
    return _call_provenance(value, exact)


def _dispatch_constructor(
    self: IncrementalPointsToSolver,
    item: InclusionConstraint,
    desc: AtomDescriptor,
    *,
    final: bool,
    exact: bool,
    heap_context: ContextId | None = None,
) -> _CallTransfer:
    cls, site = self._intern.intern_atom(desc), item.stmt_id
    planner = OOPMROProcessor(self._intern, self._norm, self._options)
    context = self._context_selector.root_context() if heap_context is None else heap_context
    call = _ConstructorCall(item, planner, final, exact, context)
    opened = self._open(site)
    if (
        self._options.mro_and_descriptor_mode is MRODescriptorMode.DISABLED
        or not _CLASS_MUTATIONS.isdisjoint(self._attribute_writes)
        or not self._register_constructor_layouts(planner, cls, call.sources)
    ):
        return _CallTransfer(
            opened, tuple(sorted(call.sources)), callee_resolved=False, opaque_effect=True
        )
    arguments_empty = self._constructor_arguments_empty(item)
    result = planner.handle_class_call(
        cls,
        site,
        allocate=partial(self._allocate_instance, call),
        activate=partial(self._activate_constructor, call),
        arguments_empty=arguments_empty,
    )
    self._record_completed_initializers(call, result)
    stopped = result == _BOTTOM and (
        bool(call.errors) or (not call.invoked and arguments_empty is False)
    )
    return _CallTransfer(
        result if stopped else result.join(opened, self._norm),
        tuple(sorted(call.sources)),
        opaque_effect=not stopped,
        binding_errors=frozenset(call.errors),
        no_normal_flow=stopped,
    )


def _record_completed_initializers(
    self: IncrementalPointsToSolver, call: _ConstructorCall, result: _Value
) -> None:
    if not call.initializers or not result.is_closed_exact():
        return
    site = call.item.scope_id, call.item.stmt_id
    completed = {
        (scope, receiver)
        for scope, receiver in call.initializers
        if result.v_exact.contains(receiver)
    }
    if completed:
        self._class_init_bindings.setdefault(site, set()).update(completed)
