"""Incremental conservative inclusion solver and certificate rederivation."""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum
from functools import partial
from itertools import chain, pairwise
from typing import Literal, TypeVar

from pythonstan.graph.cfg_model import (
    BasicBlock,
    BlockId,
    ControlFlowGraph,
    EdgeChannel,
    ScopeId,
    StmtId,
)
from pythonstan.graph.dominator import DominatorTree
from pythonstan.tcb_core import ir_ops as ops, protocols
from pythonstan.tcb_core.global_base.class_graph_cache import ClassGraphs
from pythonstan.tcb_core.global_base import (
    builtin_summaries as summaries,
    call_support_v31,
    solver_calls_async,
    starred_generators_v31,
    operator_invocation_v31,
    decorator_returns_v31,
    solver_constructors_oop,
    solver_heap_containers,
    solver_invalidation,
    solver_worklist,
)
from pythonstan.tcb_core.global_base import normal_builtins, solver_descriptors
from pythonstan.tcb_core.global_base.descriptor_plan import DescriptorIndex
from pythonstan.tcb_core.global_base.provenance_contexts import ProvenanceFrames
from pythonstan.tcb_core.global_base.contract_store import ContractStore
from pythonstan.tcb_core.global_base import scoped_runtime_v31 as scoped
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingErrorKind,
    BindingPlan,
    BoundArgument,
    CallableTarget,
    CallArguments,
    CallBindingError,
    CallBindProcessor,
    MethodBinding,
    OpenCallBinding,
    PartialBinding,
    ScopeCallerClosureTable,
)
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConstraintKind,
    DictionaryLiteralLayout,
    InclusionConstraint,
    encode_tuple_index_key,
)
from pythonstan.tcb_core.global_base.container_iter_processor import (
    ContainerAndIterProcessor,
    SuspensionChannel,
    SuspensionKind,
    SuspensionPhase,
    SuspensionSummary,
    suspension_kind,
    suspension_slot,
)
from pythonstan.tcb_core.global_base.context_selector import ContextId, ContextSelector
from pythonstan.tcb_core.global_base.oop_mro_processor import (
    ClassLayout,
    ConstructorPhase,
    DescriptorBinding,
    FieldEvidence,
    OOPMROProcessor,
    compute_c3_mro,
)
from pythonstan.tcb_core.global_base.solver_calls_async import (
    _ASYNC_GENERATOR as _ASYNC_GENERATOR,
    _ASYNC_GENERATOR_ADVANCE as _ASYNC_GENERATOR_ADVANCE,
    _ASYNC_GENERATOR_METHODS as _ASYNC_GENERATOR_METHODS,
    _call_provenance as _call_provenance,
    _CallTransfer as _CallTransfer,
    _GeneratorContext as _GeneratorContext,
)
from pythonstan.tcb_core.global_base.solver_constructors_oop import (
    _CLASS_MUTATIONS as _CLASS_MUTATIONS,
    _CONSTRUCTOR_HOOKS as _CONSTRUCTOR_HOOKS,
    _ConstructorCall as _ConstructorCall,
    _InitializerBinding as _InitializerBinding,
)
from pythonstan.tcb_core.global_base.solver_heap_containers import (
    _ASYNC_GENERATOR_HOOKS as _ASYNC_GENERATOR_HOOKS,
    _DICT_VIEW_CALLS as _DICT_VIEW_CALLS,
    _DICT_VIEW_METHODS as _DICT_VIEW_METHODS,
    _NATIVE_DICT_MEMBERS as _NATIVE_DICT_MEMBERS,
    _single_closed_atom as _single_closed_atom,
)
from pythonstan.tcb_core.global_base.solver_invalidation import (
    _EMPTY_FP as _EMPTY_FP,
    ActiveAnchorRedirect as ActiveAnchorRedirect,
    ActiveEdge as ActiveEdge,
    DependencyFingerprint as DependencyFingerprint,
    EdgeKind as EdgeKind,
    _Certificate as _Certificate,
    compute_forward_cone_nodes as compute_forward_cone_nodes,
)
from pythonstan.tcb_core.global_base.solver_worklist import (
    _NO_CONSUMER as _NO_CONSUMER,
    _WorklistOrder as _WorklistOrder,
)
from pythonstan.tcb_core.global_base.stdlib_stub_loader import load_stdlib_stub_catalog
from pythonstan.tcb_core.ir_nodes import (
    IRAllocObj,
    IRAssignConst,
    IRCallStmt,
    IRCatchExc,
    IRClassDef,
    IRCopyVar,
    IRFuncDef,
    IRImportStmt,
    IRLoadAttr,
    IRLoadSubscr,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRStoreAttr,
    IRYieldStmt,
    ParamSigSpec,
    ScopeKind,
    stmt_read_vars,
    stmt_write_vars,
)
from pythonstan.tcb_core.lattice import product_lattice as lattice
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    CertId,
    OpenBoundaryPort,
    OpenPortKind,
    PortId,
    SessionInternTable,
    SlotDescriptor,
    SlotId,
    SlotKind,
    make_anchor_slot_desc,
    make_call_target_slot_desc,
)
from pythonstan.tcb_core.global_base import library_boundary
from pythonstan.tcb_core.options import (
    ContextPolicyKind,
    MRODescriptorMode,
    PointerAnalysisOptions,
    SemanticRole,
)
from pythonstan.utils.immutable_map import ImmutableMap

_Value = lattice.ProductLatticeVal
_BOTTOM = lattice.ProductLatticeVal.bottom()
_EXACT = lattice.ProductLatticeVal.from_exact_atom


_Site = tuple[ScopeId, StmtId]
_Layout = TypeVar("_Layout")
_SOLVER_BUDGET_SITE = StmtId(-1)
_CALLABLE_METADATA = frozenset({"__code__", "__defaults__", "__kwdefaults__", "*"})
_CLASS_LOOKUP_HOOKS = frozenset(
    {"__dict__", "__get__", "__getattr__", "__getattribute__", "__set_name__", "__slots__"}
)
_NAMESPACE_MUTATORS = frozenset(
    {
        "__builtins__",
        "__import__",
        "delattr",
        "eval",
        "exec",
        "globals",
        "locals",
        "setattr",
        "vars",
    }
)
_REFLECTIVE_ATTRIBUTES = frozenset(
    {"__delattr__", "__dict__", "__setattr__", "f_builtins", "modules"}
)
_CONTEXT_HOOKS = frozenset(("__enter__", "__exit__"))
_ITERATOR_HOOKS = frozenset(("__iter__", "__next__"))
_CONTEXT_DECORATOR = "contextlib.contextmanager"
_PARTIAL_FACTORY = "functools.partial"
_PARTIAL_KEYWORD_ACCESS = frozenset(("attrgetter", "getattr", "keywords", "__getattribute__"))


def _record_layout(layouts: dict[AtomId, _Layout | None], owner: AtomId, layout: _Layout) -> None:
    layouts[owner] = layout if layouts.get(owner, layout) == layout else None


def _single_namespace_write(owner: IRScopeUnit, name: str) -> IRStmt | None:
    match [stmt for stmt in owner.stmts if name in stmt_write_vars(stmt)]:
        case [definition]:
            return definition
    return None


@dataclass(frozen=True, slots=True)
class _ModuleReference:
    name: str


class _Registry(Enum):
    SYS_MODULES = "sys.modules"


_ModuleOrigin = _ModuleReference | _Registry | str | None


def _namespace_imports(stmt: IRImportStmt) -> tuple[_ModuleOrigin, ...]:
    if stmt.relative_level:
        return ()
    module = stmt.module_qualname
    if stmt.imported_symbol is None:
        root = module.partition(".")[0]
        if root != module and root == stmt.target_var:
            return _ModuleReference(root), _ModuleReference(module)
        return (_ModuleReference(module),)
    if module == "sys" and stmt.imported_symbol == "modules":
        return (_Registry.SYS_MODULES,)
    return ()


def _namespace_origins(
    stmt: IRStmt, bindings: Mapping[str, set[_ModuleOrigin]]
) -> Collection[_ModuleOrigin]:
    match stmt:
        case IRImportStmt():
            return _namespace_imports(stmt)
        case IRCopyVar(source=source):
            return bindings.get(source, ())
        case IRAssignConst(lit_val=str() as value):
            return (value,)
        case IRLoadAttr(base_var=base, attr_name="modules"):
            if _ModuleReference("sys") in bindings.get(base, ()):
                return (_Registry.SYS_MODULES,)
        case IRLoadSubscr(base_var=base, index_var=index):
            if _Registry.SYS_MODULES in bindings.get(base, ()):
                return tuple(
                    _ModuleReference(key) for key in _module_registry_keys(bindings, index)
                )
    return ()


def _module_registry_keys(
    bindings: Mapping[str, set[_ModuleOrigin]], index: str
) -> tuple[str, ...]:
    values = bindings.get(index, ())
    if not values or any(not isinstance(value, str) for value in values):
        return ("*",)
    return tuple(value for value in values if isinstance(value, str))


def _propagate_namespace_origins(
    statements: Sequence[IRStmt], bindings: dict[str, set[_ModuleOrigin]]
) -> bool:
    changed = False
    for stmt in statements:
        sources = _namespace_origins(stmt, bindings) or (None,)
        for target in stmt_write_vars(stmt):
            bucket = bindings.setdefault(target, set())
            if not bucket.issuperset(sources):
                bucket.update(sources)
                changed = True
    return changed


def _module_class_writes(scope: IRScopeUnit) -> set[str]:
    class_writes = tuple(
        stmt
        for stmt in scope.stmts
        if isinstance(stmt, IRStoreAttr) and stmt.attr_name == "__class__"
    )
    if not class_writes:
        return set()
    bindings: dict[str, set[_ModuleOrigin]] = {"__name__": {scope.module_qualname}}
    # These are possible origins only, including origins from another branch or iteration.
    changed = True
    while changed:
        changed = _propagate_namespace_origins(scope.stmts, bindings)
    return {
        origin.name
        for stmt in class_writes
        for origin in bindings.get(stmt.base_var, ())
        if isinstance(origin, _ModuleReference)
    }


def _first_positional_parameter(sig: ParamSigSpec) -> str | None:
    return next(chain(sig.posonly_params, sig.pos_or_kw_params), None)


def _may_reflectively_mutate_namespace(stmt: IRStmt) -> bool:
    if isinstance(stmt, IRImportStmt):
        return stmt.module_qualname in {"builtins", "__builtin__", "importlib"} or (
            stmt.module_qualname == "sys" and stmt.imported_symbol == "modules"
        )
    if isinstance(stmt, IRLoadAttr) and stmt.attr_name in _REFLECTIVE_ATTRIBUTES:
        return True
    return not _NAMESPACE_MUTATORS.isdisjoint(stmt_read_vars(stmt))


def _may_access_partial_state(stmt: IRStmt) -> bool:
    # The native state setter can replace the target, arguments, and keyword mapping.
    if isinstance(stmt, IRLoadAttr) and stmt.attr_name == "__setstate__":
        return True
    return (
        isinstance(stmt, IRLoadAttr) and stmt.attr_name in _PARTIAL_KEYWORD_ACCESS
    ) or not _PARTIAL_KEYWORD_ACCESS.isdisjoint(stmt_read_vars(stmt))


@dataclass(frozen=True, slots=True)
class _PostSuiteProperty:
    module: IRScopeUnit
    declaration: IRClassDef
    getter_load: IRLoadAttr
    factory: IRCallStmt
    store: IRStoreAttr
    allocations: Mapping[StmtId, StmtId]


@dataclass(slots=True)
class _PropertyReadPort:
    solver: IncrementalPointsToSolver
    call: InclusionConstraint
    getter: IRScopeUnit
    producers: set[SlotId]
    publish: bool

    def read_field(self, receiver: AtomId, name: str, site: StmtId) -> FieldEvidence:
        slot = self.solver._field(receiver, name)
        self.producers.add(slot)
        return FieldEvidence(self.solver._slot(slot))

    def invoke(self, function: AtomId, args: tuple[AtomId, ...], site: StmtId) -> _Value:
        (receiver,) = args
        if (
            self.solver._intern.get_atom(function).qualname != self.getter.qualname
            or site != self.call.stmt_id
        ):
            return _BOTTOM
        result = self.solver._dispatch_function(
            self.call, self.getter, receiver, final=False, exact=True,
            producers=tuple(sorted(self.producers)),
        )
        self.producers.update(result.producers)
        returned = self.solver._intern.intern_slot(
            SlotDescriptor(SlotKind.RET, self.getter.scope_id, "return")
        )
        if (
            result.no_normal_flow or result.binding_errors or result.opaque_effect
            or returned not in result.producers or self.solver._slot(returned) != result.value
        ):
            return _BOTTOM
        if self.publish and _single_closed_atom(result.value) is not None:
            self.solver._record_call(self.call, self.getter.qualname, True, conditional=True)
        return result.value


@dataclass(frozen=True, slots=True)
class _ZipInput:
    elements: tuple[SlotId, ...]
    wildcard: SlotId


@dataclass(frozen=True, slots=True)
class CallSiteEvidence:
    """Distinguish callee identity from a possible unmodeled invocation."""

    callee_closed: bool
    opaque_effect: bool
    binding_errors: frozenset[CallBindingError] = frozenset()

    def join(self, other: CallSiteEvidence) -> CallSiteEvidence:
        """Combine multiple modeled invocations at the same source site."""
        return CallSiteEvidence(
            self.callee_closed and other.callee_closed,
            self.opaque_effect or other.opaque_effect,
            self.binding_errors | other.binding_errors,
        )


def _class_definitions(scopes: Mapping[ScopeId, IRScopeUnit]) -> dict[str, list[IRClassDef]]:
    definitions: dict[str, list[IRClassDef]] = {}
    for scope in scopes.values():
        for stmt in scope.stmts:
            if isinstance(stmt, IRClassDef) and stmt.child_scope_id in scopes:
                child = scopes[stmt.child_scope_id]
                definitions.setdefault(child.qualname, []).append(stmt)
    return definitions


def _property_shadowed(scope: IRScopeUnit) -> bool:
    return "property" in scope.local_vars or any(
        "property" in stmt_write_vars(stmt)
        or (isinstance(stmt, IRImportStmt) and stmt.imported_symbol == "*")
        for stmt in scope.stmts
    )


def _suspending_definitions(scopes: Mapping[ScopeId, IRScopeUnit]) -> dict[ScopeId, SuspensionKind]:
    return {
        stmt.child_scope_id: kind
        for scope in scopes.values()
        for stmt in scope.stmts
        if isinstance(stmt, IRFuncDef) and (kind := suspension_kind(stmt)) is not None
    }


def _single_direct_yield(scope: IRScopeUnit) -> bool:
    sites = [stmt for stmt in scope.stmts if isinstance(stmt, IRYieldStmt | ops.IRYieldFromStmt)]
    return len(sites) == 1 and isinstance(sites[0], IRYieldStmt) and not sites[0].is_yield_from


class IncrementalPointsToSolver(protocols.PointsToGraphView):
    """Maintain an inclusion least fixed point for one analysis session."""

    _context_selector: ContextSelector
    _publication: tuple[int, object] | None = None

    def __init__(
        self,
        intern: SessionInternTable,
        norm: lattice.ConstantQuotientNormalizer,
        sym_index: protocols.SymbolIndexView,
        tamper_indexer: protocols.TamperIndexView,
        builtins: summaries.BuiltinSummaryRegistry | None = None,
        *,
        options: PointerAnalysisOptions | None = None,
    ) -> None:
        """Create an empty graph and retain only session-local collaborators."""
        self._intern, self._norm, self._sym_index = intern, norm, sym_index
        self._tamper_indexer = tamper_indexer
        self._options: PointerAnalysisOptions = options or PointerAnalysisOptions()
        opts = self._options
        self._builtins = builtins or summaries.BuiltinSummaryRegistry(opts)
        self._stdlib = load_stdlib_stub_catalog(opts)
        self._containers = ContainerAndIterProcessor(opts, intern, norm)
        self._context_factories: dict[AtomDescriptor, ScopeId] = {}
        self._generator_contexts: dict[AtomId, _GeneratorContext] = {}
        self._generator_bodies: dict[AtomId, ScopeId] = {}
        self._native_async_generators: set[AtomId] = set()
        self._binder = CallBindProcessor(opts)
        self._ordering = _WorklistOrder(opts.worklist_schedule_policy)
        self._budget_exhausted = False
        self._budget_unsettled_cone: frozenset[SlotId] = frozenset()
        self._vals: dict[SlotId, _Value] = {}
        self._base_facts: dict[SlotId, list[tuple[_Value, CertId | None]]] = {}
        self._out_edges: dict[SlotId, list[ActiveEdge]] = {}
        self._incoming_sources: dict[SlotId, dict[SlotId, int]] = {}
        self._suspended_coarse_edges: dict[SlotId, list[ActiveEdge]] = {}
        self._cert_index: dict[CertId, _Certificate] = {}
        self._fallbacked_anchors: set[SlotId] = set()
        self._worklist: deque[SlotId] = deque()
        self._in_queue: set[SlotId] = set()
        self._dynamic: list[InclusionConstraint] = []
        self._dependencies: dict[SlotId, set[SlotId]] = {}
        self._callers: dict[ScopeId, set[tuple[ScopeId, StmtId]]] = {}
        self._reset_call_projections()
        self._call_evidence: dict[_Site, CallSiteEvidence] = {}
        self._entry_evidence: dict[_Site, CallSiteEvidence] = {}
        self._class_init_bindings: dict[_Site, set[_InitializerBinding]] = {}
        self._caller_closure = ScopeCallerClosureTable()
        self._external_roots: set[AtomId] = set()
        self._unresolved_entry_dispatch = False
        self._settled = False
        self._invalidations: set[CertId] = set()
        all_units = map(sym_index.get_scope_unit, sym_index.scope_ids_in_project())
        self._scopes = {unit.scope_id: unit for unit in all_units}
        self._by_name = {scope.qualname: scope for scope in self._scopes.values()}
        self._descriptors = DescriptorIndex(self._scopes)
        self._plan = self._options.fixpoint
        self._frames = ProvenanceFrames()
        self.contracts = ContractStore()
        self._stage_one = self._plan is not None and self._plan.stage_one
        self._scalar_sites: set[StmtId] = set()
        self._builtin_blocks = (
            normal_builtins.blocked_names(tuple(self._scopes.values())) if self._stage_one else set()
        )
        self._implicit_targets: set[ScopeId] = set()
        self._register_context_scopes(opts)
        self._statement_scopes = {
            stmt.stmt_id: scope.scope_id for scope in self._scopes.values() for stmt in scope.stmts
        }
        self._suspending = _suspending_definitions(self._scopes)
        self.open_library_scopes = library_boundary.addressable(self._scopes, self._options.external_library_callers)
        self._explicit_calls, self._async_iteration_sites = self._index_protocol_calls()
        self._initialize_object_inventory()

    def _initialize_object_inventory(self) -> None:
        self._initialize_generator_expressions()
        self._operator_sites = operator_invocation_v31.sites(self)
        self._return_stages = decorator_returns_v31.discover(self)
        self._decorator_projections: dict[StmtId, tuple[ScopeId, str, int]] = {}
        self._initialize_partial_factories()
        self._super_operations = tuple(
            (scope, stmt)
            for scope in self._scopes.values()
            for stmt in scope.stmts
            if isinstance(stmt, ops.IRSuperResolve)
        )
        self._tuple_layouts: dict[AtomId, tuple[SlotId, ...] | None] = {}
        self._zip_arguments: dict[AtomId, tuple[SlotId, ...]] = {}
        self._dictionary_layouts: dict[AtomId, DictionaryLiteralLayout | None] = {}
        self._dictionary_identity_births: set[AtomId] = set()
        self._constructed_instances: dict[AtomId, AtomId] = {}
        self._native_dictionary_births: set[AtomId] = set()
        self._source_class_namespaces: dict[AtomId, bool] = {}
        self._source_class_calls: dict[AtomId, tuple[StmtId, ...]] = {}
        self._mutable_module_classes = set[str]().union(
            *map(_module_class_writes, self._scopes.values())
        )
        self._advisory_class_reads: dict[SlotId, InclusionConstraint] = {}
        self._declared_calls: dict[StmtId, InclusionConstraint] = {}
        self._entry_calls_by_callee: dict[SlotId, InclusionConstraint] = {}
        self._container_literal_sites = {
            stmt.stmt_id: stmt
            for scope in self._scopes.values()
            for stmt in scope.stmts
            if isinstance(stmt, IRAllocObj) and stmt.alloc_kind in ("list", "dict")
        }
        self._literal_typeerror_initializers: dict[StmtId, InclusionConstraint] = {}
        self._attribute_writes: set[str | None] = set()
        self._class_namespace_reflection = any(
            _may_reflectively_mutate_namespace(stmt)
            for scope in self._scopes.values()
            for stmt in scope.stmts
        )
        self._class_defs = _class_definitions(self._scopes)
        self._known_bases = ClassGraphs()
        self._constructor_sites: dict[ScopeId, tuple[IRStmt, ...]] = {}
        self._class_prefixes: dict[ScopeId, bool] = {}
        self._post_suite_property = self._plan_post_suite_property()
        self._property_shadow_modules = {
            scope.module_qualname for scope in self._scopes.values() if _property_shadowed(scope)
        }

    def _initialize_partial_factories(self) -> None:
        self._partial_factories: dict[AtomDescriptor, InclusionConstraint] = {}
        self._partial_state_access = any(
            _may_access_partial_state(stmt)
            for scope in self._scopes.values()
            for stmt in scope.stmts
        )
        self._partial_imports_inert = all(
            stmt.relative_level == 0 and stmt.module_qualname == "functools"
            for scope in self._scopes.values()
            for stmt in scope.stmts
            if isinstance(stmt, IRImportStmt)
        )

    def _initialize_generator_expressions(self) -> None:
        self._generator_expression_inputs: dict[AtomId, SlotId] = {}
        self._resumed_generator_expressions: set[ScopeId] = set()
        self._deferred_generator_expressions = frozenset(
            stmt.generator_body
            for scope in self._scopes.values()
            for stmt in scope.stmts
            if isinstance(stmt, IRCallStmt) and stmt.generator_body is not None
        )
        self._generator_empty_sources = self._generator_exhaustion_sources()

    def _generator_exhaustion_sources(self) -> dict[StmtId, tuple[ScopeId, str]]:
        if not self._deferred_generator_expressions:
            return {}
        sources = {}
        for scope in self._scopes.values():
            for acquire, create in pairwise(scope.stmts):
                match acquire, create:
                    case (
                        ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_INIT, target=iterator),
                        IRCallStmt(
                            func_var="$opaque_GeneratorExp", generator_body=body,
                            pos_args=[(argument, False)], kw_args=(),
                        ),
                    ) if body is not None and argument == iterator:
                        if self._generator_has_empty_exit(scope, acquire, create, body):
                            sources[create.stmt_id] = scope.scope_id, acquire.operand_var
        return sources

    def _generator_has_empty_exit(
        self, owner: IRScopeUnit, acquire: ops.IRUnaryOp, create: IRCallStmt, body: ScopeId,
    ) -> bool:
        scope = self._scopes.get(body)
        if scope is None or scope.parent_scope_id != owner.scope_id or not scope.is_comprehension:
            return False
        try:
            outer_graph = self._sym_index.get_cfg(owner.scope_id)
            body_graph = self._sym_index.get_cfg(body)
        except KeyError:
            return False
        normal = outer_graph.succs(BlockId(acquire.stmt_id), EdgeChannel.NORMAL)
        return tuple(edge.dst for edge in normal) == (BlockId(create.stmt_id),) and (
            self._empty_generator_exhaustion_path(scope, body_graph)
        )

    @staticmethod
    def _empty_generator_exhaustion_path(scope: IRScopeUnit, graph: ControlFlowGraph) -> bool:
        match scope.stmts:
            case [
                IRAssignConst() as entry,
                ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_NEXT, operand_var=".0") as advance,
                *_, IRCatchExc(target_var=None, exc_type_vars=("builtins.StopIteration",)) as stop,
                IRAssignConst() as tail,
            ] if entry.target.startswith("$block_") and tail.target.startswith("$block_"):
                normal = (
                    (graph.entry_block, BlockId(entry.stmt_id)),
                    (BlockId(entry.stmt_id), BlockId(advance.stmt_id)),
                    (BlockId(stop.stmt_id), BlockId(tail.stmt_id)),
                    (BlockId(tail.stmt_id), graph.normal_exit_block),
                )
                return all(
                    tuple(edge.dst for edge in graph.succs(at, EdgeChannel.NORMAL)) == (next_block,)
                    for at, next_block in normal
                ) and any(
                    edge.dst == BlockId(stop.stmt_id)
                    and edge.caught_exc_names == ("builtins.StopIteration",)
                    for edge in graph.succs(BlockId(advance.stmt_id), EdgeChannel.EXCEPTION)
                )
        return False

    def _register_context_scopes(self, opts: PointerAnalysisOptions) -> None:
        self._context_selector = ContextSelector(opts, self._intern)
        self._context_returns: dict[tuple[ScopeId, ContextId], BoundArgument] = {}
        self._context_progress = False
        self._return_parameters: dict[ScopeId, str] = {}
        self._factory_sites: dict[ScopeId, StmtId] = {}
        self._factory_calls: dict[ScopeId, InclusionConstraint] = {}
        for scope in self._scopes.values():
            name, site = self._context_selector.register_scope(scope)
            if name is not None:
                self._return_parameters[scope.scope_id] = name
            if site is not None:
                self._factory_sites[scope.scope_id] = site

    def _join_into(self, slot: SlotId, val: _Value) -> None:
        previous = self._slot(slot)
        joined = previous.join(val, self._norm)
        if joined != previous:
            self._settled = False
            self._vals[slot] = joined
            if slot not in self._in_queue:
                self._in_queue.add(slot)
                self._worklist.append(slot)

    def add_base_fact(
        self, slot: SlotId, val: lattice.ProductLatticeVal, cert_id: CertId | None = None
    ) -> None:
        """Join a fixed fact, recording certificate ownership for later deletion."""
        facts = self._base_facts.setdefault(slot, [])
        fact = (val, cert_id)
        if fact not in facts:
            self._publication = None
            facts.append(fact)
            if cert_id is not None:
                self._cert_index.setdefault(cert_id, _Certificate()).facts.append(slot)
            self._join_into(slot, val)

    def add_open_proposal(
        self, slot: SlotId, hint: _Value, first_formal: SlotId | None = None
    ) -> bool:
        """A proposal may only attach to a live open frame of the requested site."""
        if hint.v_exact or not hint.v_heur:
            return False
        destinations = (slot, self._frames.public_peer(slot))
        placed = False
        for dst in destinations:
            if dst is None or not self._slot(dst).omega_open:
                continue
            self.add_base_fact(dst, hint)
            placed = True
        if placed and first_formal is not None and self._plan is None:
            self.add_base_fact(first_formal, _Value(omega_open=hint.omega_open))
        return placed

    def add_edge(
        self, src: SlotId, dst: SlotId, kind: EdgeKind, cert_id: CertId | None = None
    ) -> None:
        """Add an inclusion edge and synchronously replay its source evidence."""
        if self._ordering.native_incidence and (type(src) is not int or type(dst) is not int):
            self._ordering.native_incidence = False
        edge = ActiveEdge(src, dst, kind, cert_id)
        saved = (
            self._suspended_coarse_edges.get(dst) if kind is EdgeKind.DEFAULT_COARSE_SUB else None
        )
        bucket = saved if saved is not None else self._out_edges.setdefault(src, [])
        if edge not in bucket:
            self._publication = None
            self._settled = False
            bucket.append(edge)
            if cert_id is not None:
                self._cert_index.setdefault(cert_id, _Certificate()).edges.append((src, edge))
            if saved is None:
                self._record_producer(src, dst)
                self._join_into(dst, self._slot(src))

    def _record_producer(self, src: SlotId, dst: SlotId) -> None:
        # Structural edges can share endpoints with another certificate or
        # with a conditional dependency. Each active incidence owns one count.
        counts = self._incoming_sources.setdefault(dst, {})
        count = counts.get(src, 0)
        counts[src] = count + 1
        if count == 0:
            self._ordering.incidence_changed = True

    def load_constraints(self, constraints: Sequence[InclusionConstraint]) -> None:
        """Install fixed transfers and retain conditional heap and call transfers."""
        self._publication = None
        for item in constraints:
            src, dst, value = item.src_slot, item.dst_slot, item.base_val
            if item.kind is ConstraintKind.BASE_FACT and dst is not None and value is not None:
                self._install_source_fact(item, dst, value)
            elif item.kind is ConstraintKind.COPY and src is not None and dst is not None:
                self._install_source_copy(item, src, dst)
            elif item.kind not in {ConstraintKind.COPY, ConstraintKind.BASE_FACT}:
                self._install_dynamic_constraint(item)
        self._index_declared_calls()
        self._frames.install(self)
        library_boundary.supply(self)

    def _index_declared_calls(self) -> None:
        if self._source_class_calls and self._entry_calls_by_callee:
            self._declared_calls = {
                item.stmt_id: item
                for item in self._dynamic
                if item.kind is ConstraintKind.CALL
                and (item.scope_id, item.stmt_id) in self._explicit_calls
            }

    def _install_dynamic_constraint(self, item: InclusionConstraint) -> None:
        self._settled = False
        routed = self._use_call_anchor(item)
        self._dynamic.append(routed)
        self._register_factory_call(routed)
        self._index_synthetic_entry(routed)
        self._depend_on_generator_entry(routed)
        if routed.literal_typeerror_initializer:
            self._literal_typeerror_initializers[routed.stmt_id] = routed
        if routed.kind is ConstraintKind.STORE_ATTR:
            self._attribute_writes.add(routed.member_name)

    def _index_synthetic_entry(self, item: InclusionConstraint) -> None:
        callee = item.src_slot
        if item.kind is not ConstraintKind.CALL or not item.synthetic_entry or callee is None:
            return
        if self._intern.get_slot(callee) == make_call_target_slot_desc(item.stmt_id):
            self._entry_calls_by_callee[callee] = item

    def _install_source_fact(self, item: InclusionConstraint, dst: SlotId, value: _Value) -> None:
        self._record_literal_layout(item, value)
        allocation = self._container_literal_sites.get(item.stmt_id)
        if allocation is not None and allocation.alloc_kind == "dict":
            self._record_native_dictionary(item, dst, value, allocation)
        if item.source_passive_class_namespace is not None or item.source_class_calls is not None:
            self._record_source_namespace(item, value)
        if item.native_key_identity:
            self._record_dictionary_key_birth(item, value)
        self.add_base_fact(dst, value)

    def _record_native_dictionary(
        self, item: InclusionConstraint, dst: SlotId, value: _Value, allocation: IRAllocObj
    ) -> None:
        owner = _single_closed_atom(value)
        if owner is None or self._statement_scopes.get(item.stmt_id) != item.scope_id:
            return
        info = self._intern.get_atom(owner)
        if (
            self._is_dictionary(owner)
            and info.alloc_stmt_id == item.stmt_id
            and dst == self._variable(self._scopes[item.scope_id], allocation.target)
        ):
            self._native_dictionary_births.add(owner)

    def _record_source_namespace(self, item: InclusionConstraint, value: _Value) -> None:
        atom = _single_closed_atom(value)
        if atom is None or self._statement_scopes.get(item.stmt_id) != item.scope_id:
            return
        descriptor = self._intern.get_atom(atom)
        if descriptor.kind is not AtomKind.CLASS:
            return
        declarations = self._class_defs.get(descriptor.qualname, ())
        if not any(decl.stmt_id == item.stmt_id for decl in declarations):
            return
        if (passive := item.source_passive_class_namespace) is not None:
            self._source_class_namespaces[atom] = (
                self._source_class_namespaces.get(atom, True) and passive
            )
        if item.source_class_calls is not None:
            self._source_class_calls[atom] = item.source_class_calls

    def _install_source_copy(self, item: InclusionConstraint, src: SlotId, dst: SlotId) -> None:
        if not item.deferred_dictionary_initializer:
            self.add_edge(src, dst, self._copy_kind(item, dst))

    def _record_literal_layout(self, item: InclusionConstraint, value: _Value) -> None:
        elements, layout = item.tuple_elements, item.dictionary_layout
        if elements is None and layout is None:
            return
        owner = _single_closed_atom(value)
        if owner is None:
            return
        atom = self._intern.get_atom(owner)
        if atom.kind is not AtomKind.INSTANCE or atom.alloc_stmt_id != item.stmt_id:
            return
        if atom.class_qualname == "builtins.tuple" and elements is not None:
            _record_layout(self._tuple_layouts, owner, elements)
        if atom.class_qualname == "builtins.dict" and layout is not None:
            _record_layout(self._dictionary_layouts, owner, layout)

    def _record_dictionary_key_birth(self, item: InclusionConstraint, value: _Value) -> None:
        key = _single_closed_atom(value)
        if key is None or self._statement_scopes.get(item.stmt_id) != item.scope_id:
            return
        if self._scopes[item.scope_id].kind is ScopeKind.MODULE and self._intern.get_atom(
            key
        ).kind in {AtomKind.CLASS, AtomKind.FUNCTION}:
            self._dictionary_identity_births.add(key)

    def _register_factory_call(self, item: InclusionConstraint) -> None:
        if (
            item.kind is ConstraintKind.CALL
            and self._factory_sites.get(item.scope_id) == item.stmt_id
            and not (item.pos_arg_slots or item.kw_arg_slots)
        ):
            self._factory_calls[item.scope_id] = item

    def _copy_kind(self, item: InclusionConstraint, dst: SlotId) -> EdgeKind:
        if (
            item.anchor_slot == dst
            or self._intern.get_slot(dst).kind is SlotKind.CALL_TARGET_ANCHOR
        ):
            return EdgeKind.DEFAULT_COARSE_SUB
        return EdgeKind.BASE_INCLUSION

    def _use_call_anchor(self, item: InclusionConstraint) -> InclusionConstraint:
        if (
            item.kind is not ConstraintKind.CALL
            or (item.scope_id, item.stmt_id) not in self._explicit_calls
        ):
            return item
        anchor = self._intern.intern_slot(make_call_target_slot_desc(item.stmt_id))
        if item.src_slot is not None and item.src_slot != anchor:
            self.add_edge(item.src_slot, anchor, EdgeKind.DEFAULT_COARSE_SUB)
        return replace(item, src_slot=anchor)

    def _derive(self, dst: SlotId | None, value: _Value, *sources: SlotId | None) -> None:
        if dst is not None:
            for src in sources:
                if src is not None:
                    self._add_dependency(src, dst)
            if dst not in self._suspended_coarse_edges:
                self._join_into(dst, value)

    def _add_dependency(self, src: SlotId, dst: SlotId) -> None:
        if self._ordering.native_incidence and (type(src) is not int or type(dst) is not int):
            self._ordering.native_incidence = False
        destinations = self._dependencies.setdefault(src, set())
        if dst not in destinations:
            destinations.add(dst)
            self._record_producer(src, dst)

    def _open(self, site: StmtId, kind: OpenPortKind = OpenPortKind.EXT_OPEN_TOP) -> _Value:
        return _Value.from_open_port(self._intern.intern_port(OpenBoundaryPort(kind, site)))

    def _field(self, owner: AtomId, name: str) -> SlotId:
        kind = SlotKind.FIELD_ANY if name == "*" else SlotKind.FIELD_CONST
        return self._intern.intern_slot(SlotDescriptor(kind, owner, name))

    def _slot(self, slot: SlotId | None) -> _Value:
        return _BOTTOM if slot is None else self._vals.get(slot, _BOTTOM)

    def _heap(self, item: InclusionConstraint) -> None:
        if not self._frames.live(item):
            return
        store = item.kind in {ConstraintKind.STORE_ATTR, ConstraintKind.STORE_SUBSCR}
        recv = item.dst_slot if store else item.src_slot
        known, key = self._slot(recv), item.member_name or "*"
        if (
            item.kind is ConstraintKind.LOAD_ATTR
            and item.dst_slot is not None
            and (
                self._intern.get_slot(item.dst_slot).kind is SlotKind.CALL_TARGET_ANCHOR
                or (item.scope_id, item.stmt_id) in self._async_iteration_sites
            )
        ):
            self._load_special_hook(item, known, recv, key)
            return
        if self._load_index_partition(item, known):
            return
        for atom in map(AtomId, known.all_known_atoms()):
            self._transfer_heap_member(
                item, atom, key, recv, store=store, exact=known.v_exact.contains(atom)
            )
        if not store and known.omega_open:
            self._derive(item.dst_slot, _Value(omega_open=known.omega_open), recv)

    def _transfer_heap_member(
        self,
        item: InclusionConstraint,
        atom: AtomId,
        key: str,
        recv: SlotId | None,
        *,
        store: bool,
        exact: bool,
    ) -> None:
        field, fallback = self._field(atom, key), self._field(atom, "*")
        if store:
            value = self._heap_store_value(item, atom, recv, fallback, exact=exact)
            self._derive(field, value, recv, item.src_slot)
            if item.kind is ConstraintKind.STORE_SUBSCR:
                self._derive(fallback, value, recv, item.src_slot)
            return
        member, wildcard = self._slot(field), self._slot(fallback)
        if (
            item.kind is ConstraintKind.LOAD_ATTR
            and exact
            and self._native_object_member(atom, key)
        ):
            # The native method cannot be shadowed by an element of its receiver.
            wildcard = _Value(omega_open=wildcard.omega_open)
            if key == "get" or key in _ASYNC_GENERATOR_HOOKS:
                # These methods also have no writable instance attribute.
                member = _Value(omega_open=member.omega_open)
        value = member.join(wildcard, self._norm)
        cls_field = None
        dictionary_elements: tuple[SlotId, ...] = ()
        if item.kind is ConstraintKind.LOAD_ATTR:
            attribute, cls_field = self._read_attribute_member(
                item, atom, key, recv, field, fallback, exact=exact
            )
            value = value.join(attribute, self._norm).join(self._slot(cls_field), self._norm)
        elif (layout := self._dictionary_layouts.get(atom)) is None:
            value = value.join(solver_descriptors.subscript(self, item, atom, exact), self._norm)
        elif layout.defer_initial_fields:
            dictionary_elements = tuple(element for _, element in layout.entries)
            value = self._read_deferred_dictionary(value, fallback, dictionary_elements)
        value = _call_provenance(value, exact)
        self._derive(item.dst_slot, value, recv, field, fallback, cls_field, *dictionary_elements)

    def _heap_store_value(
        self,
        item: InclusionConstraint,
        atom: AtomId,
        receiver: SlotId | None,
        fallback: SlotId,
        *,
        exact: bool,
    ) -> _Value:
        value = self._slot(item.src_slot)
        if item.kind is ConstraintKind.STORE_ATTR and self._mutable_module_classes:
            owner = self._intern.get_atom(atom)
            if owner.kind is AtomKind.MODULE and (
                "*" in self._mutable_module_classes
                or owner.qualname in self._mutable_module_classes
            ):
                self._notify_tamper(item.stmt_id, (owner,), dynamic=True, external=False)
                effect = self._open(item.stmt_id, OpenPortKind.EXTERNAL_MUT)
                self._derive(fallback, effect, receiver, item.src_slot)
                return _call_provenance(value, False).join(effect, self._norm)
        return _call_provenance(value, exact)

    def _read_attribute_member(
        self,
        item: InclusionConstraint,
        atom: AtomId,
        key: str,
        recv: SlotId | None,
        field: SlotId,
        fallback: SlotId,
        *,
        exact: bool,
    ) -> tuple[_Value, SlotId | None]:
        attribute = solver_descriptors.attribute(self, item, atom, key, exact)
        if attribute is None:
            attribute = self._attribute(atom, key, item.stmt_id, exact=exact)
        if exact and self._post_suite_property is not None:
            self._read_post_suite_property(item, atom)
        class_field = self._class_value_field(atom, key, recv)
        if class_field is None and recv is not None and exact and self._declared_calls:
            self._publish_advisory_class_field(item, atom, key, recv, field, fallback)
        return attribute, class_field

    def _plan_post_suite_property(self) -> _PostSuiteProperty | None:
        if self._options.mro_and_descriptor_mode is not MRODescriptorMode.FULL_C3_AND_DESCRIPTORS:
            return None
        modules = [scope for scope in self._scopes.values() if scope.kind is ScopeKind.MODULE]
        if len(modules) != 1 or self._class_namespace_reflection:
            return None
        (module,) = modules
        match module.stmts:
            case [IRClassDef() as declaration, IRLoadAttr() as getter, IRCallStmt() as factory,
                  IRStoreAttr() as store, *tail]:
                if not self._matches_property_assignment(declaration, getter, factory, store):
                    return None
                reads = self._ordered_property_receivers(
                    declaration.target_var, store.attr_name, tail,
                )
                if reads and self._normal_property_sequence(module):
                    return _PostSuiteProperty(module, declaration, getter, factory, store, reads)
        return None

    @staticmethod
    def _matches_property_assignment(
        declaration: IRClassDef, getter: IRLoadAttr, factory: IRCallStmt, store: IRStoreAttr,
    ) -> bool:
        cls = declaration.target_var
        return (
            not (
                declaration.base_vars or declaration.metaclass_var
                or declaration.keyword_vars or declaration.decorator_vars
            )
            and getter.base_var == store.base_var == cls
            and not store.attr_name.startswith("__")
            and factory.target == store.value_var
            and (factory.func_var, factory.pos_args, factory.kw_args)
            == ("property", ((getter.target, False),), ())
        )

    @staticmethod
    def _ordered_property_receivers(
        cls: str, member: str, tail: Sequence[IRStmt],
    ) -> dict[StmtId, StmtId]:
        births: dict[str, StmtId] = {}
        writes = {cls, "property"}
        reads = {}
        for statement in tail:
            var = None
            match statement:
                case IRCallStmt(func_var=name, target=str() as dst, pos_args=(), kw_args=()) if (
                    name == cls
                ):
                    var = dst
                    births[dst] = statement.stmt_id
                case IRLoadAttr(attr_name=name, base_var=receiver, target=dst) if (
                    name == member and receiver in births
                ):
                    var = dst
                    reads[statement.stmt_id] = births[receiver]
            if var is None or var in writes:
                return {}
            writes.add(var)
        return reads

    def _normal_property_sequence(self, unit: IRScopeUnit) -> bool:
        try:
            graph = self._sym_index.get_cfg(unit.scope_id)
        except KeyError:
            return False
        block = graph.entry_block
        for statement in chain((None,), unit.stmts):
            expected = () if statement is None else (statement.stmt_id,)
            if graph.get_block(block).stmts != expected:
                return False
            edges = graph.succs(block)
            normal = [edge.dst for edge in edges if edge.channel is EdgeChannel.NORMAL]
            if len(normal) != 1:
                return False
            (block,) = normal
            allowed = {
                (EdgeChannel.NORMAL, block),
                (EdgeChannel.EXCEPTION, graph.uncaught_exc_exit_block),
            }
            if any((edge.channel, edge.dst) not in allowed for edge in edges):
                return False
        return block == graph.normal_exit_block

    def _literal_property_getter(self, owner: IRScopeUnit, name: str) -> IRScopeUnit | None:
        match owner.stmts:
            case [IRFuncDef(decorator_vars=(), is_async=False) as declaration] if (
                declaration.target_var == name
                and name not in _CLASS_LOOKUP_HOOKS | _CONSTRUCTOR_HOOKS
            ):
                child = self._scopes[declaration.child_scope_id]
                match child.stmts:
                    case [IRAssignConst(target=literal), IRReturnStmt(value_var=operand)] if (
                        literal == operand and self._normal_property_sequence(child)
                    ):
                        graph = self._sym_index.get_cfg(child.scope_id)
                        if not graph.preds(graph.uncaught_exc_exit_block):
                            return child
        return None

    def _read_post_suite_property(
        self, item: InclusionConstraint, receiver: AtomId, *, publish: bool = False
    ) -> None:
        plan = self._post_suite_property
        assert plan is not None
        if item.scope_id != plan.module.scope_id or item.member_name != plan.store.attr_name:
            return
        alloc = self._intern.get_atom(receiver).alloc_stmt_id
        cls = self._constructed_instances.get(receiver)
        if cls is None or alloc is None or plan.allocations.get(item.stmt_id) != alloc:
            return
        owner = self._scopes[plan.declaration.child_scope_id]
        if (
            self._source_class_namespaces.get(cls) is not True
            or not self._stable_property_environment(owner)
        ):
            return
        getter = self._literal_property_getter(owner, plan.getter_load.attr_name)
        if getter is None:
            return
        sources = self._live_post_suite_property(plan, item, cls, receiver, getter)
        if sources is not None:
            self._resolve_post_suite_property(plan, item, cls, receiver, getter, sources, publish)

    def _live_post_suite_property(
        self, plan: _PostSuiteProperty, item: InclusionConstraint, cls: AtomId, receiver: AtomId,
        getter: IRScopeUnit,
    ) -> set[SlotId] | None:
        class_slot = self._variable(plan.module, plan.declaration.target_var)
        getter_slot = self._variable(plan.module, plan.getter_load.target)
        anchor = self._intern.intern_slot(make_call_target_slot_desc(plan.factory.stmt_id))
        builtin = self._intern.intern_atom(
            AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.property")
        )
        accessor = self._intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, getter.qualname))
        if any(self._slot(slot) != _EXACT(atom) for slot, atom in (
            (class_slot, cls), (getter_slot, accessor), (anchor, builtin),
        )):
            return None
        if (
            item.src_slot is None
            or self._slot(item.src_slot).all_known_atoms() != _EXACT(receiver).v_exact
        ):
            return None
        sources = {class_slot, getter_slot, anchor, item.src_slot}
        if not self._live_property_write(plan, cls, sources):
            return None
        return sources if self._direct_builtin_object_base(cls, sources) else None

    def _live_property_write(
        self, plan: _PostSuiteProperty, cls: AtomId, sources: set[SlotId]
    ) -> bool:
        result = self._variable(plan.module, plan.store.value_var)
        field = self._field(cls, plan.store.attr_name)
        wildcard = self._field(cls, "*")
        sources.update((result, field, wildcard))
        opened = self._open(plan.factory.stmt_id)
        return self._slot(result) == self._slot(field) == opened and self._slot(wildcard) == _BOTTOM

    def _resolve_post_suite_property(
        self,
        plan: _PostSuiteProperty,
        item: InclusionConstraint,
        cls: AtomId,
        receiver: AtomId,
        getter: IRScopeUnit,
        sources: set[SlotId],
        publish: bool,
    ) -> None:
        parent = self._intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.object"))
        accessor = self._intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, getter.qualname))
        name = plan.store.attr_name
        qualified = f"{self._intern.get_atom(cls).qualname}.{name}"
        descriptor = self._intern.intern_atom(
            AtomDescriptor(AtomKind.PROPERTY_DESC, qualified, plan.factory.stmt_id)
        )
        planner = OOPMROProcessor(self._intern, self._norm, self._options)
        planner.register_class(parent, ClassLayout())
        members: ImmutableMap[str, _Value] = ImmutableMap.empty()
        planner.register_class(cls, ClassLayout(
            (parent,), members.put(name, _EXACT(descriptor)), namespace_open=True,
            definite_members=frozenset({name}),
            definite_absent_members=frozenset({"__getattribute__"}),
        ))
        planner.register_receiver(receiver, cls)
        planner.register_descriptor(descriptor, DescriptorBinding(getter=accessor))
        source = self._variable(plan.module, plan.getter_load.target)
        call = replace(item, kind=ConstraintKind.CALL, src_slot=source)
        port = _PropertyReadPort(self, call, getter, sources, publish)
        value = planner.resolve_attr_load(receiver, name, item.stmt_id, port)
        if value.is_closed_exact():
            self._derive(item.dst_slot, value, *sorted(sources))

    def _read_deferred_dictionary(
        self, value: _Value, fallback: SlotId, elements: tuple[SlotId, ...]
    ) -> _Value:
        return solver_heap_containers._read_deferred_dictionary(self, value, fallback, elements)

    def _load_index_partition(self, item: InclusionConstraint, known: _Value) -> bool:
        return solver_heap_containers._load_index_partition(self, item, known)

    def _load_tuple_partition(self, item: InclusionConstraint, known: _Value) -> bool:
        return solver_heap_containers._load_tuple_partition(self, item, known)

    def _exact_tuple_selection(
        self, known: _Value, index: _Value
    ) -> tuple[SlotDescriptor, SlotId] | None:
        return solver_heap_containers._exact_tuple_selection(self, known, index)

    def _is_dictionary(self, owner: AtomId) -> bool:
        return solver_heap_containers._is_dictionary(self, owner)

    def _is_list_literal(self, owner: AtomId) -> bool:
        return solver_heap_containers._is_list_literal(self, owner)

    def _native_object_member(self, owner: AtomId, key: str) -> bool:
        return solver_heap_containers._native_object_member(self, owner, key)

    def _dictionary_key_boundary(self, item: InclusionConstraint, index: _Value) -> None:
        solver_heap_containers._dictionary_key_boundary(self, item, index)

    def _load_dictionary_partition(self, item: InclusionConstraint, known: _Value) -> bool:
        return solver_heap_containers._load_dictionary_partition(self, item, known)

    def _read_partitioned_dictionary(
        self,
        item: InclusionConstraint,
        owner: AtomId,
        layout: DictionaryLiteralLayout,
        index: _Value,
    ) -> bool:
        return solver_heap_containers._read_partitioned_dictionary(self, item, owner, layout, index)

    def _dictionary_partitions(
        self, owner: AtomId, layout: DictionaryLiteralLayout
    ) -> tuple[dict[SlotDescriptor, SlotId], dict[SlotDescriptor, SlotId]] | None:
        return solver_heap_containers._dictionary_partitions(self, owner, layout)

    def _partition_dictionary_key(
        self, owner: AtomId, key: _Value, occupied: Collection[SlotDescriptor]
    ) -> SlotDescriptor:
        return solver_heap_containers._partition_dictionary_key(self, owner, key, occupied)

    def _canonical_dictionary_key(self, owner: AtomId, key: SlotId) -> SlotDescriptor | None:
        return solver_heap_containers._canonical_dictionary_key(self, owner, key)

    def _publish_dictionary_partitions(
        self, exact: Mapping[SlotDescriptor, SlotId], layout: DictionaryLiteralLayout
    ) -> None:
        solver_heap_containers._publish_dictionary_partitions(self, exact, layout)

    def _read_dictionary_element(
        self,
        item: InclusionConstraint,
        owner: AtomId,
        layout: DictionaryLiteralLayout,
        element: SlotId,
        residual: Mapping[SlotDescriptor, SlotId],
    ) -> None:
        solver_heap_containers._read_dictionary_element(
            self, item, owner, layout, element, residual
        )

    def _plain_namespace_owner(
        self, cls: AtomId, sources: set[SlotId], *, descriptor_payload: bool = False
    ) -> IRScopeUnit | None:
        if self._source_class_namespaces.get(cls) is False:
            return None
        if not self._direct_builtin_object_base(cls, sources) or not _CLASS_MUTATIONS.isdisjoint(
            self._attribute_writes
        ):
            return None
        owner = self._by_name.get(self._intern.get_atom(cls).qualname)
        if owner is None or self._mro_module_tampered(owner.module_qualname):
            return None
        for stmt in owner.stmts:
            if _CLASS_LOOKUP_HOOKS.intersection(stmt_write_vars(stmt)):
                return None
            if not self._namespace_statement(owner, stmt, sources, descriptor_payload):
                return None
        return owner

    def _namespace_statement(
        self, owner: IRScopeUnit, stmt: IRStmt, sources: set[SlotId], descriptor_payload: bool
    ) -> bool:
        if isinstance(stmt, IRAssignConst | IRCopyVar | IRFuncDef):
            return True
        return (
            descriptor_payload
            and isinstance(stmt, IRCallStmt)
            and self._constructor_literal_typeerror(owner, stmt, sources)
        )

    def _class_value_kind(
        self, atom: AtomId, sources: set[SlotId], receiving_namespace_proved: bool
    ) -> bool:
        info = self._intern.get_atom(atom)
        if info.kind in {AtomKind.FUNCTION, AtomKind.BUILTIN_FUNC}:
            return False
        if summaries.is_immutable_builtin_kind(info.kind):
            return True
        cls = self._constructed_instances.get(atom)
        if cls is None:
            return False
        proved_payload = (
            receiving_namespace_proved and self._source_class_namespaces.get(cls) is True
        )
        return (
            self._plain_namespace_owner(cls, sources, descriptor_payload=proved_payload) is not None
        )

    def _class_value_field(self, recv: AtomId, key: str, read_slot: SlotId | None) -> SlotId | None:
        if (
            self._class_namespace_reflection
            or key.startswith("__")
            or self._writes_field(key)
            or not _CLASS_LOOKUP_HOOKS.isdisjoint(self._attribute_writes)
            or self._options.mro_and_descriptor_mode
            is not MRODescriptorMode.FULL_C3_AND_DESCRIPTORS
        ):
            return None
        source = self._class_value_source(recv, key, read_slot)
        if source is None:
            return None
        cls, binding, sources = source
        value = self._slot(binding)
        destination = self._field(cls, key)
        sources.add(binding)
        namespace_proved = self._source_class_namespaces.get(cls) is True
        if not all(
            self._class_value_kind(AtomId(atom), sources, namespace_proved)
            for atom in value.all_known_atoms()
        ):
            return None
        self._derive(destination, value, *sorted(sources))
        return destination

    def _publish_advisory_class_field(
        self,
        item: InclusionConstraint,
        recv: AtomId,
        key: str,
        read_slot: SlotId,
        field: SlotId,
        fallback: SlotId,
    ) -> None:
        sources = {read_slot, field, fallback}
        candidate = self._advisory_class_field(recv, key, read_slot, field, sources)
        if candidate.v_heur and item.dst_slot is not None:
            value = candidate.join(self._open(item.stmt_id), self._norm)
            self._derive(item.dst_slot, value, *sorted(sources))
            self._advisory_class_reads[item.dst_slot] = item

    def _advisory_class_field(
        self, recv: AtomId, key: str, read_slot: SlotId, field: SlotId, sources: set[SlotId]
    ) -> _Value:
        if (
            self._options.mro_and_descriptor_mode is not MRODescriptorMode.FULL_C3_AND_DESCRIPTORS
            or key.startswith("__")
            or self._class_namespace_reflection
            or not _CLASS_MUTATIONS.isdisjoint(self._attribute_writes)
            or not _CLASS_LOOKUP_HOOKS.isdisjoint(self._attribute_writes)
            or self._slot(field).all_known_atoms()
        ):
            return _BOTTOM
        cls = self._live_entry_receiver_class(recv, read_slot, sources)
        if cls is None or not self._ordinary_declared_class(cls, sources):
            return _BOTTOM
        binding = self._advisory_factory_binding(cls, key, sources)
        if binding is None:
            return _BOTTOM
        owner = self._scopes[binding.scope_id]
        local = self._variable(owner, key)
        sources.add(local)
        return self._advisory_factory_instance(binding, local, sources)

    def witnessed_delete_receivers(
        self, scope: IRScopeUnit, stmt: IRCallStmt
    ) -> list[AtomDescriptor]:
        """Revalidate the factory receipt for a captured typed deletion receiver."""
        operands = stmt.subscript_delete
        if not self._settled or not self._advisory_class_reads or operands is None:
            return []
        if not self._has_literal_delete_index(scope, stmt, operands.index_var):
            return []
        receiver = self._variable(scope, operands.receiver_var)
        item = self._advisory_read_for_slot(receiver)
        if item is None or item.scope_id != scope.scope_id:
            return []
        shared = self._slot(receiver).v_heur.intersection(self._live_advisory_read(item).v_heur)
        return [
            self._intern.get_atom(atom)
            for atom in map(AtomId, shared)
            if not self._class_is_opaque_operand(self._constructed_instances[atom])
        ]

    def _class_is_opaque_operand(self, owner: AtomId) -> bool:
        for call in self._dynamic:
            evidence = self._call_evidence.get((call.scope_id, call.stmt_id))
            if evidence is None or not evidence.opaque_effect:
                continue
            args = (
                *(slot for slot, _ in call.pos_arg_slots),
                *(slot for _, slot in call.kw_arg_slots),
            )
            if any(self._uses_atom(slot, owner) for slot in args):
                return True
        return False

    def _uses_atom(self, slot: SlotId, atom: AtomId) -> bool:
        value = self._slot(slot)
        return value.v_exact.contains(atom) or value.v_heur.contains(atom)

    def _has_literal_delete_index(self, scope: IRScopeUnit, stmt: IRCallStmt, name: str) -> bool:
        if self._scopes.get(scope.scope_id) is not scope:
            return False
        for prior, current in pairwise(scope.stmts):
            if current == stmt:
                return isinstance(prior, IRAssignConst) and prior.target == name
        return False

    def _advisory_read_for_slot(self, slot: SlotId) -> InclusionConstraint | None:
        value = self._slot(slot)
        if value.v_exact or len(value.v_heur) != 1 or not value.omega_open:
            return None
        sources = self._incoming_sources.get(slot, {})
        if len(sources) != 1:
            return None
        origin = next(iter(sources))
        if origin in self._suspended_coarse_edges:
            return None
        return self._advisory_class_reads.get(origin)

    def _live_advisory_read(self, item: InclusionConstraint) -> _Value:
        read_slot, key = item.src_slot, item.member_name
        if read_slot is None or key is None:
            return _BOTTOM
        base = self._slot(read_slot)
        if len(base.v_exact) != 1 or base.v_heur:
            return _BOTTOM
        atom = AtomId(next(iter(base.v_exact)))
        name = self._intern.get_atom(atom).class_qualname
        owner = self._sym_index.resolve_qualname(name) if name is not None else None
        if owner is None or self._class_is_opaque_operand(owner):
            return _BOTTOM
        field = self._field(atom, key)
        return self._advisory_class_field(atom, key, read_slot, field, set())

    def _ordinary_declared_class(self, cls: AtomId, sources: set[SlotId]) -> bool:
        if cls not in self._source_class_calls:
            return False
        info = self._intern.get_atom(cls)
        scope = self._by_name.get(info.qualname)
        if scope is None or self._mro_module_tampered(scope.module_qualname):
            return False
        return self._direct_builtin_object_base(cls, sources) and all(
            _CLASS_LOOKUP_HOOKS.isdisjoint(stmt_write_vars(stmt)) for stmt in scope.stmts
        )

    def _direct_builtin_object_base(self, cls: AtomId, sources: set[SlotId]) -> bool:
        graph, bases = self._class_graph(cls)
        sources.update(bases)
        builtin_object = self._intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.object"))
        return graph.get(cls) == (builtin_object,)

    def _advisory_factory_binding(
        self, cls: AtomId, key: str, sources: set[SlotId]
    ) -> InclusionConstraint | None:
        owner = self._by_name[self._intern.get_atom(cls).qualname]
        if key not in owner.local_vars:
            return None
        namespace_slot = self._field(cls, key)
        sources.add(namespace_slot)
        if self._slot(namespace_slot).all_known_atoms():
            return None
        match _single_namespace_write(owner, key):
            case IRCallStmt(stmt_id=site) if self._source_class_calls[cls] == (site,):
                return self._declared_calls.get(site)
        return None

    def _advisory_factory_instance(
        self, binding: InclusionConstraint, local: SlotId, sources: set[SlotId]
    ) -> _Value:
        factory = _single_closed_atom(self._slot(binding.src_slot))
        if factory is None or binding.dst_slot is None:
            return _BOTTOM
        inner = self._direct_project_factory_call(factory)
        if inner is None or inner.src_slot is None or inner.dst_slot is None:
            return _BOTTOM
        cls = self._advisory_payload_class(inner.src_slot, sources)
        if cls is None:
            return _BOTTOM
        assert binding.src_slot is not None
        sources.update((binding.src_slot, binding.dst_slot, inner.src_slot, inner.dst_slot))
        outgoing = self._slot(binding.dst_slot)
        actual, namespace = self._slot(inner.dst_slot), self._slot(local)
        shared = outgoing.v_exact.intersection(actual.v_exact).intersection(namespace.v_exact)
        known = _BOTTOM.v_heur
        for atom in map(AtomId, shared):
            if (
                self._constructed_instances.get(atom) == cls
                and self._intern.get_atom(atom).alloc_stmt_id == inner.stmt_id
            ):
                known = known.add(atom)
        ports = outgoing.omega_open.union(actual.omega_open).union(namespace.omega_open)
        return _Value(v_heur=known, omega_open=ports)

    def _advisory_payload_class(self, target: SlotId, sources: set[SlotId]) -> AtomId | None:
        cls = _single_closed_atom(self._slot(target))
        if cls is None or not self._ordinary_declared_class(cls, sources):
            return None
        for site in self._source_class_calls[cls]:
            inert = self._literal_typeerror_initializers.get(site)
            if inert is None or not self._live_typeerror_site(inert, sources):
                return None
        return cls

    def _direct_project_factory_call(self, factory: AtomId) -> InclusionConstraint | None:
        descriptor = self._intern.get_atom(factory)
        if descriptor.kind is not AtomKind.FUNCTION:
            return None
        scope = self._by_name.get(descriptor.qualname)
        if (
            scope is None
            or scope.free_vars
            or scope.cell_bindings
            or scope.scope_id in self._suspending
        ):
            return None
        statements = scope.stmts
        # A source docstring lowers to an otherwise unused string constant.
        match next(iter(statements), None):
            case IRAssignConst(lit_val=str(), target=prefix) if prefix.startswith("$"):
                statements = statements[1:]
        match statements:
            case [
                IRCallStmt(stmt_id=site, target=str() as result),
                IRReturnStmt(value_var=returned),
            ] if result == returned:
                return self._declared_calls.get(site)
        return None

    def _class_value_source(
        self, recv: AtomId, key: str, read_slot: SlotId | None
    ) -> tuple[AtomId, SlotId, set[SlotId]] | None:
        info = self._intern.get_atom(recv)
        sources: set[SlotId] = set()
        cls = recv if info.kind is AtomKind.CLASS else self._constructed_instances.get(recv)
        if cls is None and read_slot is not None:
            cls = self._passive_entry_receiver_class(recv, read_slot, sources)
        if cls is None:
            return None
        owner = self._plain_namespace_owner(cls, sources)
        if owner is None or key not in owner.local_vars:
            return None
        if not isinstance(_single_namespace_write(owner, key), IRAssignConst | IRCopyVar):
            return None
        return cls, self._variable(owner, key), sources

    def _passive_entry_receiver_class(
        self, receiver: AtomId, parameter: SlotId, sources: set[SlotId]
    ) -> AtomId | None:
        cls = self._live_entry_receiver_class(receiver, parameter, sources)
        return cls if cls is not None and self._source_class_namespaces.get(cls) is True else None

    def _live_entry_receiver_class(
        self, receiver: AtomId, parameter: SlotId, sources: set[SlotId]
    ) -> AtomId | None:
        info = self._intern.get_atom(receiver)
        if info.kind is not AtomKind.INSTANCE:
            return None
        binding = self._ordinary_entry_method(self._intern.get_slot(parameter))
        if binding is None:
            return None
        method, owner, first = binding
        if info.class_qualname != owner.qualname:
            return None
        owner_atom = self._intern.intern_atom(AtomDescriptor(AtomKind.CLASS, owner.qualname))
        method_atom = self._intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, method.qualname))
        producers = self._incoming_sources.get(parameter, {})
        for callee in producers:
            entry = self._entry_calls_by_callee.get(callee)
            if entry is None or not self._live_entry_value(
                callee, method_atom, method_atom, entry.stmt_id, OpenPortKind.EXT_OPEN_TOP
            ):
                continue
            argument = self._entry_first_argument(entry, first)
            if (
                argument is not None
                and argument in producers
                and self._live_entry_value(
                    argument, receiver, method_atom, entry.stmt_id, OpenPortKind.UNRESOLVED_PARAM
                )
            ):
                sources.update((callee, argument))
                return owner_atom
        return None

    def _ordinary_entry_method(
        self, parameter: SlotDescriptor
    ) -> tuple[IRScopeUnit, IRScopeUnit, str] | None:
        if parameter.kind is not SlotKind.PARAM or parameter.version_tag:
            return None
        method = self._scopes.get(ScopeId(parameter.owner_id))
        if method is None or method.param_sig is None:
            return None
        owner = self._enclosing_class(method)
        if owner is None:
            return None
        first = parameter.key_label
        if _first_positional_parameter(method.param_sig) != first:
            return None
        if not self._declares_entry_method(owner, method, first):
            return None
        return method, owner, first

    def _declares_entry_method(self, owner: IRScopeUnit, method: IRScopeUnit, first: str) -> bool:
        name = method.qualname.removeprefix(f"{owner.qualname}.")
        if self._writes_field(name) or any(first in stmt_write_vars(stmt) for stmt in method.stmts):
            return False
        match _single_namespace_write(owner, name):
            case IRFuncDef(child_scope_id=child, decorator_vars=()):
                return child == method.scope_id
        return False

    def _writes_field(self, name: str) -> bool:
        """Check the field label, where missing write names are represented by '*'."""
        writes = self._attribute_writes
        if name == "*":
            return not writes.isdisjoint(("*", "", None))
        return bool(name) and name in writes

    def _entry_first_argument(self, entry: InclusionConstraint, name: str) -> SlotId | None:
        if not entry.pos_arg_slots:
            return None
        argument, star = entry.pos_arg_slots[0]
        expected = SlotDescriptor(SlotKind.PRODUCER_ANCHOR, entry.stmt_id, f"argument:{name}")
        return argument if not star and self._intern.get_slot(argument) == expected else None

    def _live_entry_value(
        self, slot: SlotId, atom: AtomId, method: AtomId, site: StmtId, port_kind: OpenPortKind
    ) -> bool:
        value = self._slot(slot)
        if value.v_heur or len(value.v_exact) != 1 or not value.v_exact.contains(atom):
            return False
        if len(value.omega_open) != 1:
            return False
        port = self._intern.get_port(PortId(next(iter(value.omega_open))))
        return port == OpenBoundaryPort(port_kind, site, method)

    def _load_special_hook(
        self, item: InclusionConstraint, known: _Value, receiver: SlotId | None, name: str
    ) -> None:
        site = item.scope_id, item.stmt_id
        if name in _ASYNC_GENERATOR_HOOKS or site in self._async_iteration_sites:
            self._load_async_generator_hook(item, known, receiver, name)
            return
        value = _Value(omega_open=known.omega_open)
        if not known.all_known_atoms().is_empty():
            value = value.join(self._open(item.stmt_id), self._norm)
        for owner in map(AtomId, known.all_known_atoms()):
            is_instance = self._intern.get_atom(owner).kind is AtomKind.INSTANCE
            is_generator = name in _ITERATOR_HOOKS and owner in self._generator_bodies
            if is_instance or is_generator:
                exact = known.v_exact.contains(owner)
                cls = solver_descriptors.runtime_name(self._intern.get_atom(owner))
                if cls and not known.is_closed_exact() and self._descriptors.may_inherit(cls, name):
                    # An inherited protocol on an open allocation is a conditional hint.
                    exact = False
                hook = self._attribute(owner, name, item.stmt_id, exact=exact)
                value = value.join(_call_provenance(hook, exact), self._norm)
        self._derive(item.dst_slot, value, receiver)

    def _index_protocol_calls(self) -> tuple[set[_Site], dict[_Site, ops.IRUnaryOp]]:
        explicit = set()
        asynchronous = {}
        for scope in self._scopes.values():
            for stmt in scope.stmts:
                if isinstance(stmt, IRCallStmt):
                    explicit.add((scope.scope_id, stmt.stmt_id))
                elif isinstance(stmt, ops.IRUnaryOp) and stmt.is_async_iteration:
                    asynchronous[scope.scope_id, stmt.stmt_id] = stmt
        return explicit, asynchronous

    def _native_async_iteration_operand(
        self, item: InclusionConstraint, hook: str
    ) -> SlotId | None:
        stmt = self._async_iteration_sites.get((item.scope_id, item.stmt_id))
        if stmt is None:
            return None
        expected = "__aiter__" if stmt.op is ops.UnaryOpKind.ITER_INIT else "__anext__"
        if hook != expected or item.member_name != hook:
            return None
        return self._variable(self._scopes[item.scope_id], stmt.operand_var)

    def _load_async_generator_hook(
        self, item: InclusionConstraint, known: _Value, receiver: SlotId | None, hook: str
    ) -> None:
        value = self._open(item.stmt_id).join(_Value(omega_open=known.omega_open), self._norm)
        if (
            receiver is not None
            and receiver == self._native_async_iteration_operand(item, hook)
            and item.dst_slot == self._intern.intern_slot(make_call_target_slot_desc(item.stmt_id))
        ):
            for owner in map(AtomId, known.v_exact):
                if owner in self._native_async_generators:
                    member = self._attribute(owner, hook, item.stmt_id, exact=True)
                    value = value.join(member, self._norm)
        self._derive(item.dst_slot, value, receiver)

    def _attribute(self, owner: AtomId, key: str, site: StmtId, *, exact: bool) -> _Value:
        desc = self._intern.get_atom(owner)
        if desc.kind is AtomKind.SUPER_PROXY and desc.qualname.startswith("$super:"):
            parts = desc.qualname.split(":")
            if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
                def_cls, run_cls = AtomId(int(parts[1])), AtomId(int(parts[2]))
                bases, _ = self._class_graph(run_cls)
                order, opened = compute_c3_mro(run_cls, bases)
                if not opened and def_cls in order:
                    for anc in order[order.index(def_cls) + 1 :]:
                        anc_desc = self._intern.get_atom(anc)
                        if anc_desc.qualname.startswith("$ext_base:"):
                            return self._open(site)
                        decl = self._descriptors.direct(anc_desc.qualname, key)
                        if decl is not None and desc.receiver_atom is not None:
                            method = solver_descriptors.method(self, decl, desc.receiver_atom, site)
                            return _call_provenance(method, exact)
                        m_atom = self._sym_index.resolve_qualname(f"{anc_desc.qualname}.{key}")
                        if m_atom is not None:
                            m_desc = self._intern.get_atom(m_atom)
                            if m_desc.kind is AtomKind.FUNCTION and desc.receiver_atom is not None:
                                m_atom = self._intern.intern_atom(
                                    AtomDescriptor(AtomKind.BOUND_METHOD, m_desc.qualname, receiver_atom=desc.receiver_atom)
                                )
                            return _call_provenance(_EXACT(m_atom), exact)
            return self._open(site)
        runtime = solver_descriptors.runtime_name(desc)
        if runtime and (decl := solver_descriptors.lookup(self, runtime, key)) is not None:
            return solver_descriptors.method(self, decl, owner, site)
        qualified = f"{desc.class_qualname or desc.qualname}.{key}"
        rule = self._builtins.lookup(qualified)
        if rule.kind is not summaries.BuiltinTransferKind.UNMODELED_NATIVE_EXT or (
            exact and self._known_protocol_hook(owner, key)
        ):
            stub = AtomDescriptor(AtomKind.BUILTIN_FUNC, qualified, receiver_atom=owner)
            return _EXACT(self._intern.intern_atom(stub))
        atom = self._sym_index.resolve_qualname(qualified)
        if atom is None:
            return self._open(site)
        target = self._intern.get_atom(atom)
        if desc.kind is AtomKind.MODULE and target == AtomDescriptor(
            AtomKind.INSTANCE, target.qualname
        ):
            # The symbol index identifies an ordinary module binding by name.
            # Its stored value still needs a runtime publication proof.
            return _EXACT(atom).join(self._open(site), self._norm)
        if target.kind is AtomKind.FUNCTION and desc.kind is AtomKind.INSTANCE:
            bound = AtomDescriptor(AtomKind.BOUND_METHOD, target.qualname, receiver_atom=owner)
            atom = self._intern.intern_atom(bound)
        return _EXACT(atom)

    def _known_protocol_hook(self, owner: AtomId, key: str) -> bool:
        return (key in _CONTEXT_HOOKS and owner in self._generator_contexts) or (
            key in _ITERATOR_HOOKS and self._has_iterator_summary(owner)
        ) or (
            key in _ASYNC_GENERATOR_HOOKS and owner in self._native_async_generators
        )

    def _has_iterator_summary(self, owner: AtomId) -> bool:
        return owner in self._generator_bodies or owner in self._zip_arguments

    def _notify_tamper(
        self, site: StmtId, reached: Sequence[AtomDescriptor], *, dynamic: bool, external: bool
    ) -> None:
        changed = set(self._tamper_indexer.notify_points_to_delta(site, dynamic, external, reached))
        for cert, record in self._cert_index.items():
            if record.fingerprint.sealed_modules & changed:
                self._invalidations.add(cert)

    def _builtin_effects(
        self,
        item: InclusionConstraint,
        rule: summaries.BuiltinSummaryRule,
        args: tuple[SlotId, ...],
    ) -> None:
        dynamic = rule.kind is summaries.BuiltinTransferKind.ATTR_REFLECT_WRITE
        external = rule.mutates_reachable_args
        if not (dynamic or external):
            return
        candidates = args if external else args[:1]
        atoms = {AtomId(a) for arg in candidates for a in self._slot(arg).all_known_atoms()}
        reached = tuple(map(self._intern.get_atom, sorted(atoms)))
        site = item.stmt_id
        self._notify_tamper(site, reached, dynamic=dynamic, external=external)
        effect = self._open(site, OpenPortKind.EXTERNAL_MUT)
        for atom in sorted(atoms):
            self._derive(self._field(atom, "*"), effect, item.src_slot, *args)

    def _builtin(
        self,
        item: InclusionConstraint,
        rule: summaries.BuiltinSummaryRule,
        args: tuple[SlotId, ...],
    ) -> _Value:
        self._builtin_effects(item, rule, args)
        if rule.return_atom_kind is AtomKind.CONST_NONE:
            return _EXACT(self._intern.intern_atom(AtomDescriptor(AtomKind.CONST_NONE, "None")))
        result = self._open(item.stmt_id, rule.emits_open_port or OpenPortKind.EXT_OPEN_TOP)
        default = rule.propagates_default_arg_idx
        if default is not None and default < len(args):
            result = result.join(self._slot(args[default]), self._norm)
        return result

    def _verified_context_decorator(self, item: InclusionConstraint, exact: bool) -> bool:
        callee = self._slot(item.src_slot)
        modules = self._sym_index.all_module_qualnames()
        trusted = (
            exact
            and callee.is_closed_exact()
            and len(callee.v_exact) == 1
            and "contextlib" not in modules
            and not any(map(self._mro_module_tampered, modules))
            and self._attribute_writes.isdisjoint(("contextmanager", "*"))
        )
        rule = self._stdlib.lookup_rule(_CONTEXT_DECORATOR, external_identity_verified=trusted)
        return rule is not None and rule.kind is summaries.BuiltinTransferKind.CONTEXTMANAGER

    def _context_decorator(self, item: InclusionConstraint, exact: bool) -> _CallTransfer:
        opened = self._open(item.stmt_id)
        if item.kw_arg_slots or len(item.pos_arg_slots) != 1 or item.pos_arg_slots[0][1]:
            return _CallTransfer(opened, opaque_effect=True)
        source, _ = item.pos_arg_slots[0]
        if not self._verified_context_decorator(item, exact):
            return _CallTransfer(opened, opaque_effect=True)
        result = _BOTTOM
        for atom in map(AtomId, self._slot(source).v_exact):
            desc = self._intern.get_atom(atom)
            target = self._by_name.get(desc.qualname)
            if desc.kind is not AtomKind.FUNCTION or target is None:
                continue
            if self._suspending.get(target.scope_id) is not SuspensionKind.GENERATOR:
                continue
            factory = AtomDescriptor(
                AtomKind.PARTIAL_CALLABLE, target.qualname, item.stmt_id, receiver_atom=atom
            )
            self._context_factories[factory] = target.scope_id
            result = result.join(_EXACT(self._intern.intern_atom(factory)), self._norm)
        return _CallTransfer(result.join(opened, self._norm), (source,), opaque_effect=True)

    def _partial_environment_stable(self) -> bool:
        modules = self._sym_index.all_module_qualnames()
        return (
            "functools" not in modules
            and not self._class_namespace_reflection
            and not self._partial_state_access
            and not self._writes_field("*")
            and self._attribute_writes.isdisjoint((*_CALLABLE_METADATA, "partial", "keywords"))
            and not any(map(self._mro_module_tampered, modules))
        )

    def _known_partial_factory(self, item: InclusionConstraint, desc: AtomDescriptor) -> bool:
        if self._sole_canonical_builtin(item.src_slot, desc):
            return True
        owner = desc.receiver_atom
        return (
            owner is not None
            and self._intern.get_atom(owner) == AtomDescriptor(AtomKind.MODULE, "functools")
            and self._slot(item.src_slot).v_heur.contains(self._intern.intern_atom(desc))
        )

    def _partial_import_chain(self, item: InclusionConstraint) -> tuple[StmtId, ...]:
        scope = self._scopes[item.scope_id]
        slot = item.src_slot
        seen: set[SlotId] = set()
        definitions: list[StmtId] = []
        while slot is not None and slot not in seen:
            seen.add(slot)
            slot = self._native_method_copy_source(slot)
            if slot is None:
                break
            descriptor = self._intern.get_slot(slot)
            if descriptor.kind is not SlotKind.VAR or descriptor.owner_id != scope.scope_id:
                break
            binding = _single_namespace_write(scope, descriptor.key_label)
            match binding:
                case IRImportStmt(
                    module_qualname="functools", imported_symbol="partial", relative_level=0
                ):
                    return (*definitions, binding.stmt_id)
            if not isinstance(binding, IRCopyVar) or binding.may_read_unbound:
                break
            definitions.append(binding.stmt_id)
        return ()

    def _partial_import_completed(self, item: InclusionConstraint) -> bool:
        sites = self._partial_import_chain(item)
        if not sites:
            return False
        graph = self._sym_index.get_cfg(item.scope_id)
        locations = {site: block for block in graph.blocks for site in block.stmts}
        invocation = locations.get(item.stmt_id)
        if invocation is None:
            return False
        dominators = DominatorTree.build(graph)
        return all(
            (block := locations.get(site)) is not None
            and self._completed_before(graph, dominators, (block, site), (invocation, item.stmt_id))
            for site in sites
        )

    @staticmethod
    def _completed_before(
        graph: ControlFlowGraph,
        dominators: DominatorTree,
        producer: tuple[BasicBlock, StmtId],
        use: tuple[BasicBlock, StmtId],
    ) -> bool:
        block, site = producer
        invocation, target = use
        if block is invocation:
            return block.stmts.index(site) < block.stmts.index(target)
        successors = graph.succs(block.block_id, EdgeChannel.NORMAL)
        if len(successors) != 1:
            return False
        (completed,) = successors
        return graph.preds(completed.dst) == successors and dominators.dominates(
            completed.dst, invocation.block_id
        )

    def _partial_factory(self, item: InclusionConstraint, desc: AtomDescriptor) -> _CallTransfer:
        rule = self._stdlib.lookup_rule(
            _PARTIAL_FACTORY, external_identity_verified=self._known_partial_factory(item, desc)
        )
        if (
            not item.pos_arg_slots
            or item.pos_arg_slots[0][1]
            or rule is None
            or not self._partial_environment_stable()
            or (item.scope_id, item.stmt_id) not in self._explicit_calls
        ):
            return _CallTransfer(self._open(item.stmt_id), opaque_effect=True)
        source = item.pos_arg_slots[0][0]
        targets = self._slot(source)
        proved = (
            self._partial_imports_inert
            and targets.is_closed_exact()
            and self._sole_canonical_builtin(item.src_slot, desc)
            and self._partial_import_completed(item)
        )
        result = self._capture_partial_targets(item, targets, proved)
        return _CallTransfer(result, (source,), opaque_effect=bool(result.omega_open))

    def _capture_partial_targets(
        self, item: InclusionConstraint, targets: _Value, proved: bool
    ) -> _Value:
        result = _Value(omega_open=targets.omega_open)
        for atom in map(AtomId, targets.v_exact):
            target = self._intern.get_atom(atom)
            if target.kind not in (AtomKind.FUNCTION, AtomKind.BOUND_METHOD):
                result = result.join(self._open(item.stmt_id), self._norm)
                continue
            wrapper = AtomDescriptor(
                AtomKind.PARTIAL_CALLABLE, target.qualname, item.stmt_id, receiver_atom=atom
            )
            self._partial_factories[wrapper] = item
            constructed = _EXACT(self._intern.intern_atom(wrapper))
            result = result.join(_call_provenance(constructed, proved), self._norm)
        if targets.v_heur or result.v_heur:
            result = result.join(self._open(item.stmt_id), self._norm)
        return result

    def _partial_positional(
        self, operands: tuple[tuple[SlotId, bool], ...]
    ) -> tuple[tuple[SlotId, bool], ...] | None:
        result: list[tuple[SlotId, bool]] = []
        for slot, star in operands:
            if not star:
                result.append((slot, False))
                continue
            owner = _single_closed_atom(self._slot(slot))
            layout = self._tuple_layouts.get(owner) if owner is not None else None
            if layout is None or len(layout) > self._options.max_tuple_exact_slots:
                return None
            result.extend((element, False) for element in layout)
        return tuple(result)

    def _partial_arguments(
        self, item: InclusionConstraint, *, capture: bool = False
    ) -> CallArguments | None:
        operands = item.pos_arg_slots[int(capture) :]
        positional = self._partial_positional(operands)
        if positional is None or any(name is None for name, _ in item.kw_arg_slots):
            return None
        return CallArguments(
            tuple(self._partial_argument(slot) for slot, _ in positional),
            tuple(
                (name, self._partial_argument(slot))
                for name, slot in item.kw_arg_slots
                if name is not None
            ),
            tuple(slot for slot, _ in operands),
        )

    def _partial_argument(self, slot: SlotId) -> BoundArgument:
        return BoundArgument(self._slot(slot), (slot,))

    def _resolve_partial(
        self, item: InclusionConstraint, desc: AtomDescriptor, creation: InclusionConstraint
    ) -> CallableTarget | None:
        target = desc.receiver_atom
        if target is None or not self._current_partial_binding(creation, target):
            return None
        captured = self._partial_arguments(creation, capture=True)
        supplied = self._partial_arguments(item)
        if captured is None or supplied is None:
            return None
        # _partial_arguments has expanded stars and validated keyword names.
        positionals = tuple(arg for arg in captured.positional if isinstance(arg, BoundArgument))
        keywords = tuple(arg for arg in captured.keywords if isinstance(arg, tuple))
        methods = {}
        target_desc = self._intern.get_atom(target)
        if target_desc.kind is AtomKind.BOUND_METHOD:
            method = self._partial_method(target_desc)
            if method is None:
                return None
            methods[target] = method
        wrapper = self._intern.intern_atom(desc)
        resolved = self._binder.resolve_callable_target(
            wrapper,
            supplied,
            self._intern,
            partials={wrapper: PartialBinding(target, positionals, keywords)},
            methods=methods,
            wraps={},
        )
        if isinstance(resolved, CallableTarget):
            args = replace(
                resolved.arguments,
                shape_producers=(*captured.shape_producers, *supplied.shape_producers),
            )
            return replace(resolved, arguments=args)
        return None

    def _partial_method(self, desc: AtomDescriptor) -> MethodBinding | None:
        function = self._sym_index.resolve_qualname(desc.qualname)
        if function is None or self._intern.get_atom(function) != AtomDescriptor(
            AtomKind.FUNCTION, desc.qualname
        ):
            return None
        return MethodBinding(function, desc.receiver_atom)

    def _dispatch_partial(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        creation: InclusionConstraint,
        *,
        final: bool,
        exact: bool,
    ) -> _CallTransfer:
        opened = _CallTransfer(self._open(item.stmt_id), callee_resolved=False, opaque_effect=True)
        resolved = self._resolve_partial(item, desc, creation)
        if resolved is None:
            return opened
        target = self._by_name.get(self._intern.get_atom(resolved.target).qualname)
        if target is None:
            return opened
        args = resolved.arguments
        positional = tuple(
            (arg.producers[0], False) for arg in args.positional if isinstance(arg, BoundArgument)
        )
        keywords = tuple(
            (entry[0], entry[1].producers[0]) for entry in args.keywords if isinstance(entry, tuple)
        )
        application = replace(item, pos_arg_slots=positional, kw_arg_slots=keywords)
        producers = tuple(
            slot
            for slot in (creation.src_slot, creation.pos_arg_slots[0][0], *args.shape_producers)
            if slot is not None
        )
        receiver = resolved.receiver
        return self._dispatch_function(
            application,
            target,
            None if receiver is None else _single_closed_atom(receiver.value),
            final=final,
            exact=exact,
            producers=producers,
        )

    def _current_partial_binding(self, creation: InclusionConstraint, atom: AtomId) -> bool:
        return (
            self._slot(creation.pos_arg_slots[0][0]).v_exact.contains(atom)
            and self._partial_environment_stable()
            and self._current_partial_factory(creation)
        )

    def _current_partial_factory(self, creation: InclusionConstraint) -> bool:
        for atom in map(AtomId, self._slot(creation.src_slot).all_known_atoms()):
            descriptor = self._intern.get_atom(atom)
            if descriptor.qualname == _PARTIAL_FACTORY and self._known_partial_factory(
                creation, descriptor
            ):
                return True
        return False

    def _suspend_call(
        self, item: InclusionConstraint, target: IRScopeUnit, kind: SuspensionKind, wrapped: bool
    ) -> _Value:
        return solver_calls_async._suspend_call(self, item, target, kind, wrapped)

    def _allocate_generator_expression(self, item: InclusionConstraint) -> None:
        """Publish the allocation while leaving the implicit iterator unbound until resume."""
        solver_calls_async._allocate_generator_expression(self, item)

    def _resume_builtin_generator_expression(
        self, item: InclusionConstraint, desc: AtomDescriptor
    ) -> None:
        solver_calls_async._resume_builtin_generator_expression(self, item, desc)

    def _resume_generator_expressions(self, item: InclusionConstraint, source: SlotId) -> None:
        solver_calls_async._resume_generator_expressions(self, item, source)

    def _resume_generator_expression(
        self, item: InclusionConstraint, source: SlotId, atom: AtomId, iterator: SlotId,
    ) -> None:
        solver_calls_async._resume_generator_expression(self, item, source, atom, iterator)

    def _closed_empty_tuple(self, iterable: SlotId) -> bool:
        return solver_calls_async._closed_empty_tuple(self, iterable)

    def _depend_on_generator_entry(self, item: InclusionConstraint) -> None:
        solver_calls_async._depend_on_generator_entry(self, item)

    def _context_protocol_stmt(
        self, item: InclusionConstraint, hook: str, args: tuple[SlotId, ...]
    ) -> tuple[ops.IRWithEnter | ops.IRWithExit, _Value] | None:
        scope = self._scopes[item.scope_id]
        stmt = next((entry for entry in scope.stmts if entry.stmt_id == item.stmt_id), None)
        if isinstance(stmt, ops.IRWithEnter):
            return stmt, _BOTTOM
        if isinstance(stmt, ops.IRWithExit):
            if len(args) != 3:
                return None
            return stmt, self._slot(args[1]) if stmt.exc_var is not None else _BOTTOM
        if not isinstance(stmt, IRCallStmt) or item.kw_arg_slots:
            return None
        return self._legacy_context_stmt(item, stmt, hook, args)

    def _legacy_context_stmt(
        self, item: InclusionConstraint, stmt: IRCallStmt, hook: str, args: tuple[SlotId, ...]
    ) -> tuple[ops.IRWithEnter | ops.IRWithExit, _Value] | None:
        if hook == "__enter__" and not args:
            return ops.IRWithEnter(stmt.stmt_id, stmt.span, stmt.func_var, stmt.target), _BOTTOM
        if (
            hook == "__exit__"
            and len(args) == 3
            and not any(star for _, star in item.pos_arg_slots)
        ):
            exception = self._slot(args[1])
            pending = None if exception == _EXACT(NONE_ATOM_ID) else stmt.func_var
            return ops.IRWithExit(stmt.stmt_id, stmt.span, stmt.func_var, pending), exception
        return None

    def _context_hook(
        self, item: InclusionConstraint, desc: AtomDescriptor, args: tuple[SlotId, ...]
    ) -> _CallTransfer | None:
        receiver = desc.receiver_atom
        data = None if receiver is None else self._generator_contexts.get(receiver)
        hook = desc.qualname.rpartition(".")[2]
        if data is None or receiver is None or hook not in _CONTEXT_HOOKS:
            return None
        opened = self._open(item.stmt_id)
        phase = self._context_protocol_stmt(item, hook, args)
        if phase is None:
            return _CallTransfer(opened, opaque_effect=True)
        stmt, exception = phase
        entering = isinstance(stmt, ops.IRWithEnter)
        (yielded, returned), producers = self._generator_exits(data.generator, data.scope)
        wrapper = SuspensionSummary(
            SuspensionKind.CONTEXT_MANAGER,
            _BOTTOM,
            _BOTTOM,
            opened,
            wrapped_generator=data.generator,
            phase=SuspensionPhase.FRESH if entering else SuspensionPhase.ENTERED,
        )
        if not _single_direct_yield(self._scopes[data.scope]):
            yielded = opened
        body = SuspensionSummary(SuspensionKind.GENERATOR, yielded, returned, opened)
        transfer = self._containers.handle_with_protocol(
            stmt, _EXACT(receiver), {receiver: wrapper, data.generator: body}, exception=exception
        )
        # The flow-insensitive solver cannot certify freshness, completion or suppression.
        normal = transfer.normal.join(opened, self._norm) if entering else opened
        return _CallTransfer(normal, producers, opaque_effect=True)

    def _iterator_hook(
        self, item: InclusionConstraint, desc: AtomDescriptor, *, exact: bool
    ) -> _CallTransfer | None:
        receiver = desc.receiver_atom
        if receiver is None or not exact or item.member_name not in _ITERATOR_HOOKS:
            return None
        if not self._has_iterator_summary(receiver):
            return None
        scope = self._scopes[item.scope_id]
        stmt = next((entry for entry in scope.stmts if entry.stmt_id == item.stmt_id), None)
        if not isinstance(stmt, ops.IRUnaryOp) or stmt.is_async_iteration:
            return None
        return self._iterator_projection(stmt, _EXACT(receiver))

    def _iterator_projection(
        self, stmt: ops.IRUnaryOp, source: _Value, *, allow_zip: bool = True
    ) -> _CallTransfer | None:
        zipped = self._zip_iteration(stmt, source) if allow_zip else None
        return self._generator_iteration(stmt, source) if zipped is None else zipped

    def _generator_iteration(self, stmt: ops.IRUnaryOp, source: _Value) -> _CallTransfer | None:
        opened = self._open(stmt.stmt_id)
        summaries: dict[AtomId, SuspensionSummary] = {}
        producers: set[SlotId] = set()
        for owner in map(AtomId, source.v_exact):
            body = self._generator_bodies.get(owner)
            if body is None:
                continue
            yielded, returned = _BOTTOM, _BOTTOM
            if stmt.op is ops.UnaryOpKind.ITER_NEXT:
                (yielded, returned), inputs = self._generator_exits(owner, body)
                producers.update(inputs)
            summaries[owner] = SuspensionSummary(
                SuspensionKind.GENERATOR, yielded, returned, opened
            )
        if not summaries:
            return None
        transfer = self._containers.handle_iter_and_generator(stmt, source, summaries)
        # The global solver does not track activation, exhaustion, or re-entrancy.
        normal = transfer.normal.join(opened, self._norm)
        return _CallTransfer(normal, tuple(sorted(producers)), opaque_effect=True)

    def _generator_exits(
        self, owner: AtomId, body: ScopeId
    ) -> tuple[tuple[_Value, _Value], tuple[SlotId, ...]]:
        yield_from = self._intern.intern_slot(SlotDescriptor(SlotKind.RET, body, "yield"))
        return_from = self._intern.intern_slot(SlotDescriptor(SlotKind.RET, body, "return"))
        yielded = self._suspension_exit_slot(owner, yield_from, SuspensionChannel.YIELD)
        returned = self._suspension_exit_slot(owner, return_from, SuspensionChannel.RETURN)
        producers = yield_from, return_from, yielded, returned
        return (self._slot(yielded), self._slot(returned)), producers

    def _suspension_exit_slot(
        self, owner: AtomId, summary: SlotId, channel: SuspensionChannel
    ) -> SlotId:
        slot = self._intern.intern_slot(suspension_slot(owner, channel))
        self._derive(slot, self._slot(summary), summary)
        return slot

    def _explicit_iteration(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        args: tuple[SlotId, ...],
        *,
        exact: bool,
    ) -> _CallTransfer | None:
        if not exact or not self._sole_iteration_builtin(item.src_slot, desc):
            return None
        scope = self._scopes[item.scope_id]
        stmt = next((entry for entry in scope.stmts if entry.stmt_id == item.stmt_id), None)
        if not isinstance(stmt, IRCallStmt):
            return None
        request = self._explicit_iteration_request(stmt, desc.qualname, len(args))
        if request is None:
            return None
        source = self._slot(args[0])
        if source == _BOTTOM:
            # A lazy producer may still be queued. Final call resolution covers missing values.
            return _CallTransfer(_BOTTOM, opaque_effect=True)
        result = self._iterator_projection(
            request, source, allow_zip=item.iterator_declarations_inert
        )
        if result is not None and len(args) == 2:
            result = replace(result, value=result.value.join(self._slot(args[1]), self._norm))
        return result

    def _sole_iteration_builtin(self, callee: SlotId | None, desc: AtomDescriptor) -> bool:
        return desc.qualname in ("builtins.iter", "builtins.next") and self._sole_canonical_builtin(
            callee, desc
        )

    def _sole_canonical_builtin(self, callee: SlotId | None, desc: AtomDescriptor) -> bool:
        name = desc.qualname
        return desc == AtomDescriptor(AtomKind.BUILTIN_FUNC, name) and self._slot(callee) == _EXACT(
            self._intern.intern_atom(desc)
        )

    @staticmethod
    def _explicit_iteration_request(
        stmt: IRCallStmt, name: str, arity: int
    ) -> ops.IRUnaryOp | None:
        advancing = name == "builtins.next"
        if stmt.kw_args or arity not in ((1, 2) if advancing else (1,)):
            return None
        if len(stmt.pos_args) != arity or any(star for _, star in stmt.pos_args):
            return None
        op = ops.UnaryOpKind.ITER_NEXT if advancing else ops.UnaryOpKind.ITER_INIT
        return ops.IRUnaryOp(
            stmt.stmt_id, stmt.span, stmt.target or stmt.func_var, op, stmt.pos_args[0][0]
        )

    def _zip_inputs(self, args: tuple[SlotId, ...]) -> tuple[_ZipInput, ...] | None:
        sources = []
        for arg in args:
            owner = _single_closed_atom(self._slot(arg))
            if owner is None or (layout := self._tuple_layouts.get(owner)) is None:
                return None
            if len(layout) > self._options.max_tuple_exact_slots:
                return None
            sources.append(_ZipInput(layout, self._field(owner, "*")))
        return tuple(sources)

    def _zip_factory(
        self, item: InclusionConstraint, desc: AtomDescriptor, args: tuple[SlotId, ...]
    ) -> _CallTransfer | None:
        if (
            not item.iterator_declarations_inert
            or self._class_namespace_reflection
            or item.kw_arg_slots
            or any(star for _, star in item.pos_arg_slots)
            or not self._sole_canonical_builtin(item.src_slot, desc)
            or self._zip_inputs(args) is None
        ):
            return None
        owner = self._intern.intern_atom(
            AtomDescriptor(AtomKind.INSTANCE, desc.qualname, item.stmt_id, desc.qualname)
        )
        self._zip_arguments[owner] = args
        return _CallTransfer(_EXACT(owner), opaque_effect=True)

    def _zip_iteration(self, stmt: ops.IRUnaryOp, source: _Value) -> _CallTransfer | None:
        owner = _single_closed_atom(source)
        if owner is None or (args := self._zip_arguments.get(owner)) is None:
            return None
        inputs = self._zip_inputs(args)
        if inputs is None:
            return None
        if stmt.op is ops.UnaryOpKind.ITER_INIT:
            return _CallTransfer(source, args, opaque_effect=True)
        if stmt.op is ops.UnaryOpKind.ITER_NEXT:
            return self._zip_next(stmt.stmt_id, owner, args, inputs)
        return None

    def _zip_next(
        self, site: StmtId, owner: AtomId, args: tuple[SlotId, ...], inputs: tuple[_ZipInput, ...]
    ) -> _CallTransfer:
        result = _BOTTOM
        producers = set(args)
        for source in inputs:
            producers.add(source.wildcard)
            boundary = _Value(omega_open=self._slot(source.wildcard).omega_open)
            result = result.join(boundary, self._norm)
        rows = zip(*(source.elements for source in inputs), strict=False)
        for position, row in enumerate(rows):
            producers.update(row)
            value = self._publish_zip_row(site, f"{owner}:{position}", row)
            result = result.join(value, self._norm)
        return _CallTransfer(result, tuple(sorted(producers)), opaque_effect=True)

    def _publish_zip_row(self, site: StmtId, row_key: str, row: tuple[SlotId, ...]) -> _Value:
        values = tuple(map(self._slot, row))
        transfer = self._containers.project_builtin_iteration(site, "zip", values, row_key=row_key)
        owner = _single_closed_atom(transfer.normal)
        if owner is None:
            return transfer.normal
        previous = self._tuple_layouts.get(owner, row)
        self._tuple_layouts[owner] = row if previous == row else None
        wildcard = self._field(owner, "*")
        for destination, value in transfer.writes:
            slot = self._intern.intern_slot(destination)
            self._derive(slot, value, *row)
            if slot != wildcard:
                self._derive(wildcard, value, *row)
        return transfer.normal

    @staticmethod
    def _parameters(sig: ParamSigSpec) -> tuple[str, ...]:
        return (
            *sig.posonly_params,
            *sig.pos_or_kw_params,
            *sig.kwonly_params,
            *filter(None, (sig.vararg_name, sig.kwarg_name)),
        )

    def _variable(self, scope: IRScopeUnit, name: str) -> SlotId:
        cell = dict((*scope.cell_bindings, *scope.free_bindings)).get(name)
        if cell is not None:
            return self._intern.intern_slot(SlotDescriptor(SlotKind.CELL, cell, ""))
        if scope.param_sig is not None and name in self._parameters(scope.param_sig):
            return self._intern.intern_slot(SlotDescriptor(SlotKind.PARAM, scope.scope_id, name))
        owner = scope.scope_id
        if name in scope.global_vars:
            owner = next(
                (
                    unit.scope_id
                    for unit in self._scopes.values()
                    if unit.kind is ScopeKind.MODULE
                    and unit.module_qualname == scope.module_qualname
                ),
                owner,
            )
        return self._intern.intern_slot(SlotDescriptor(SlotKind.VAR, owner, name))

    def _default_arguments(self, scope: IRScopeUnit, sig: ParamSigSpec) -> dict[str, BoundArgument]:
        parent = None if scope.parent_scope_id is None else self._scopes.get(scope.parent_scope_id)
        if parent is None:
            return {}
        slots = {name: self._variable(parent, name) for _, name in sig.default_init_vars}
        return {name: BoundArgument(self._slot(slot), (slot,)) for name, slot in slots.items()}

    def _write_binding(
        self,
        item: InclusionConstraint,
        scope: IRScopeUnit,
        plan: BindingPlan,
        *,
        final: bool,
        exact: bool,
    ) -> None:
        if not final and self._defer_frame(scope, plan):
            return
        bit = self._frames.route(self, item, scope.scope_id, exact, plan)
        for name, argument in plan.named:
            value = (
                self._open(item.stmt_id) if final and argument.value == _BOTTOM else argument.value
            )
            self._derive(
                self._frames.version(self._variable(scope, name), bit),
                _call_provenance(value, exact and not self._frames.conditional(item)),
                item.src_slot,
                *argument.producers,
                *plan.shape_producers,
            )
        for capture in (plan.varargs, plan.kwargs):
            if capture is not None:
                self._derive(
                    self._frames.version(self._variable(scope, capture[0]), bit),
                    self._open(item.stmt_id),
                    item.src_slot,
                    *plan.shape_producers,
                )

    def _defer_frame(self, scope: IRScopeUnit, plan: BindingPlan) -> bool:
        return scope.scope_id in self._frames.scopes and any(
            arg.value == _BOTTOM for _, arg in plan.named
        )

    def _bind(
        self,
        item: InclusionConstraint,
        scope: IRScopeUnit,
        receiver: AtomId | None,
        *,
        final: bool,
        exact: bool,
        producers: tuple[SlotId, ...] = (),
    ) -> BindingPlan | CallBindingError | OpenCallBinding:
        sig = scope.param_sig
        if sig is None:
            return OpenCallBinding("missing_parameter_signature")
        defaults = self._default_arguments(scope, sig)
        bound_self = None
        if receiver is not None:
            value = _call_provenance(_EXACT(receiver), exact)
            if self._plan is not None and not exact:
                opened = _Value(omega_open=self._slot(item.src_slot).omega_open)
                value = value.join(opened, self._norm)
            bound_self = BoundArgument(value)
        plan = self._binder.bind_constraint_call(
            item, sig, self._slot, defaults, bound_self=bound_self
        )
        if (
            isinstance(plan, CallBindingError)
            and plan.kind is BindingErrorKind.MISSING_ARGUMENT
            and scope.parent_scope_id is None
        ):
            plan = self._detached_binding(item, scope, sig, bound_self)
        if isinstance(plan, BindingPlan):
            if producers:
                plan = replace(plan, shape_producers=(*plan.shape_producers, *producers))
            self._write_binding(item, scope, plan, final=final, exact=exact)
        elif isinstance(plan, OpenCallBinding):
            self._write_open_binding(item, scope, sig, producers)
        return plan

    def _write_open_binding(
        self,
        item: InclusionConstraint,
        scope: IRScopeUnit,
        sig: ParamSigSpec,
        producers: tuple[SlotId, ...],
    ) -> None:
        inputs = tuple(src for _, src in item.kw_arg_slots) + tuple(
            src for src, _ in item.pos_arg_slots
        )
        value = self._open(item.stmt_id, OpenPortKind.OPEN_STAR_KWARG)
        bit = self._frames.route(self, item, scope.scope_id, False, None)
        for name in self._parameters(sig):
            param = self._frames.version(self._variable(scope, name), bit)
            self._derive(param, value, item.src_slot, *inputs, *producers)

    def _detached_binding(
        self,
        item: InclusionConstraint,
        scope: IRScopeUnit,
        sig: ParamSigSpec,
        receiver: BoundArgument | None,
    ) -> OpenCallBinding:
        # Detached IR summaries have no defining scope to certify a complete signature.
        first = _first_positional_parameter(sig)
        if receiver is not None and first is not None:
            self._derive(self._variable(scope, first), receiver.value, item.src_slot)
        return OpenCallBinding("detached_parameter_signature")

    def _record_call(
        self, item: InclusionConstraint, name: str, exact: bool, *, conditional: bool = False
    ) -> None:
        caller = self._scopes.get(item.scope_id)
        if item.synthetic_entry or caller is None or name.startswith("$opaque_"):
            return
        line = next(
            (stmt.span.start_line for stmt in caller.stmts if stmt.stmt_id == item.stmt_id), 0
        )
        tag: Literal["Exact", "HeuristicSeed"] = (
            "Exact" if exact and not self._frames.conditional(item) else "HeuristicSeed"
        )
        edge = protocols.RawCallEdgeDTO(caller.module_qualname, caller.qualname, line, name, tag)
        if conditional:
            self._property_calls.setdefault(item.stmt_id, set()).add(edge)
        else:
            self._calls.add(edge)
            self._calls_by_stmt.setdefault(item.stmt_id, set()).add(edge)

    def _reset_call_projections(self) -> None:
        self._calls: set[protocols.RawCallEdgeDTO] = set()
        self._calls_by_stmt: dict[StmtId, set[protocols.RawCallEdgeDTO]] = {}
        self._property_calls: dict[StmtId, set[protocols.RawCallEdgeDTO]] = {}

    def _project_call_return(
        self,
        item: InclusionConstraint,
        target: IRScopeUnit,
        plan: BindingPlan,
        receiver: AtomId | None,
        *,
        exact: bool,
    ) -> _CallTransfer | None:
        name = self._return_parameters.get(target.scope_id)
        factory = self._factory_calls.get(target.scope_id)
        if name is None and factory is None:
            return None
        if name is not None and self._context_selector.role(target) is SemanticRole.WRAPPER:
            if _CALLABLE_METADATA.isdisjoint(self._attribute_writes) and not self._mro_module_tampered(target.module_qualname):
                arg = dict(plan.named)[name]
                if arg.value != _BOTTOM:
                    self._frames.shortcuts.add(item.stmt_id)
                    return _CallTransfer(arg.value, (*arg.producers, *plan.shape_producers))
        if item.provenance_bit or not exact or not self._stable_context_binding(item, target, plan):
            return None
        context = self._module_call_context(item, target, plan, receiver)
        if context == self._context_selector.root_context():
            return None
        if name is not None:
            value = dict(plan.named)[name].value
            return self._join_context_return(item, (target.scope_id, context), plan, value)
        assert factory is not None
        return self._project_factory_allocation(factory, context)

    def _stable_context_binding(
        self, item: InclusionConstraint, target: IRScopeUnit, plan: BindingPlan
    ) -> bool:
        caller = self._scopes.get(item.scope_id)
        return (
            caller is not None
            and (
                caller.kind is ScopeKind.MODULE or
                self._context_selector.role(target) in (SemanticRole.BUILDER, SemanticRole.ROUTER)
            )
            and not plan.has_open_args
            and _CALLABLE_METADATA.isdisjoint(self._attribute_writes)
            and not self._mro_module_tampered(target.module_qualname)
        )

    def _module_call_context(
        self,
        item: InclusionConstraint,
        target: IRScopeUnit,
        plan: BindingPlan,
        receiver: AtomId | None,
    ) -> ContextId:
        sig = target.param_sig
        if (
            self._options.context_policy is ContextPolicyKind.INSENSITIVE
            and self._context_selector.role(target) is None
            and not self._options.method_context_rules
            and sig is not None
            and sig.kwarg_name is None
        ):
            return self._context_selector.root_context()
        first = None
        if plan.named:
            atoms = plan.named[0][1].value.v_exact
            if len(atoms) == 1:
                first = AtomId(next(iter(atoms)))
        keys = plan.keyword_context_keys
        return self._context_selector.select_call_context(
            self._context_selector.root_context(), item.stmt_id, target, receiver, first, keys
        )

    def _project_factory_allocation(
        self, item: InclusionConstraint, context: ContextId
    ) -> _CallTransfer | None:
        callee = _single_closed_atom(self._slot(item.src_slot))
        if callee is None:
            return None
        descriptor = self._intern.get_atom(callee)
        if not self._is_default_allocation_class(descriptor):
            return None
        heap_context = self._context_selector.select_heap_context(context, item.stmt_id)
        if heap_context == self._context_selector.root_context():
            return None
        transfer = self._dispatch_constructor(
            item, descriptor, final=False, exact=True, heap_context=heap_context
        )
        if not transfer.value.v_exact or item.src_slot is None:
            return None
        producers = tuple(sorted({item.src_slot, *transfer.producers}))
        return replace(transfer, producers=producers)

    def _is_default_allocation_class(self, descriptor: AtomDescriptor) -> bool:
        declaration = self._plain_class_definition(descriptor)
        if declaration is None or declaration.base_vars:
            return False
        scope = self._scopes.get(declaration.child_scope_id)
        if scope is None or not self._class_has_static_prefix(scope):
            return False
        return all(
            isinstance(entry, IRFuncDef)
            and not entry.decorator_vars
            and entry.target_var not in _CONSTRUCTOR_HOOKS
            for entry in scope.stmts
        )

    def _join_context_return(
        self,
        item: InclusionConstraint,
        key: tuple[ScopeId, ContextId],
        plan: BindingPlan,
        value: _Value,
    ) -> _CallTransfer:
        # Keep context values private; materialized provenance uses canonical graph slots.
        producers = {slot for _, arg in plan.named for slot in arg.producers}
        producers.update(plan.shape_producers)
        if item.src_slot is not None:
            producers.add(item.src_slot)
        prior = self._context_returns.get(key)
        if prior is not None:
            value = prior.value.join(value, self._norm)
            producers.update(prior.producers)
        combined = BoundArgument(value, tuple(sorted(producers)))
        if combined != prior:
            self._context_returns[key] = combined
            self._context_progress = True
        return _CallTransfer(combined.value, combined.producers)

    def _dispatch_function(
        self,
        item: InclusionConstraint,
        target: IRScopeUnit,
        receiver: AtomId | None,
        *,
        final: bool,
        exact: bool,
        producers: tuple[SlotId, ...] = (),
        wrapped: bool = False,
        initializing: _ConstructorCall | None = None,
    ) -> _CallTransfer:
        self._record_external_scope(item, target.scope_id, final)
        plan = self._bind(item, target, receiver, final=final, exact=exact, producers=producers)
        if isinstance(plan, CallBindingError):
            return _CallTransfer(_BOTTOM, binding_errors=frozenset((plan,)), no_normal_flow=True)
        if not item.synthetic_entry:
            caller = item.scope_id, item.stmt_id
            self._callers.setdefault(target.scope_id, set()).add(caller)
            if final:
                self._record_final_caller(item, target.scope_id, plan, exact)
        kind = self._suspending.get(target.scope_id)
        if kind is not None:
            value = self._suspend_call(item, target, kind, wrapped)
            return _CallTransfer(
                value.join(self._open(item.stmt_id), self._norm), producers, opaque_effect=True
            )
        ret = self._intern.intern_slot(SlotDescriptor(SlotKind.RET, target.scope_id, "return"))
        if isinstance(plan, BindingPlan):
            if not final and self._defer_frame(target, plan):
                return _CallTransfer(_BOTTOM, producers)
            if initializing is not None:
                self._record_bound_initializer(initializing, target, receiver, plan, exact)
            projected = self._project_call_return(item, target, plan, receiver, exact=exact)
            if projected is not None:
                return projected
        bit = self._frames.route(
            self, item, target.scope_id, exact, plan if isinstance(plan, BindingPlan) else None
        )
        ret = self._frames.version(ret, bit)
        value = self._slot(ret)
        if (
            not bit and exact and receiver is None
            and not item.synthetic_entry and not item.provenance_bit and not wrapped
            and item.stmt_id in self._return_stages.stages
            and _CALLABLE_METADATA.isdisjoint(self._attribute_writes)
        ):
            value, producers = decorator_returns_v31.narrow(
                self, item, target, plan, value, producers, final
            )
        opened = isinstance(plan, OpenCallBinding)
        if opened:
            value = value.join(self._open(item.stmt_id), self._norm)
        return _CallTransfer(value, (*producers, ret), opaque_effect=opened)

    def _record_bound_initializer(
        self,
        call: _ConstructorCall,
        target: IRScopeUnit,
        receiver: AtomId | None,
        plan: BindingPlan,
        exact: bool,
    ) -> None:
        item = call.item
        if (
            receiver is None
            or not exact
            or item.synthetic_entry
            or (item.scope_id, item.stmt_id) not in self._explicit_calls
        ):
            return
        if not self._complete_initializer_binding(target, receiver, plan):
            return
        if call.initializers is None:
            call.initializers = []
        call.initializers.append((target.scope_id, receiver))

    def _complete_initializer_binding(
        self, target: IRScopeUnit, receiver: AtomId, plan: BindingPlan
    ) -> bool:
        if not self._source_initializer_namespace(target):
            return False
        if plan.varargs is not None or plan.kwargs is not None or plan.has_open_args:
            return False
        if not plan.named or plan.named[0][1].value != _EXACT(receiver):
            return False
        return all(
            self._variable(target, name) not in self._suspended_coarse_edges
            for name, _ in plan.named
        )

    def _source_initializer_namespace(self, target: IRScopeUnit) -> bool:
        owner = self._enclosing_class(target)
        atom = self._sym_index.resolve_qualname(owner.qualname) if owner is not None else None
        return atom is not None and self._source_class_namespaces.get(atom) is True

    def _enclosing_class(self, target: IRScopeUnit) -> IRScopeUnit | None:
        parent = target.parent_scope_id
        owner = self._scopes.get(parent) if parent is not None else None
        return owner if owner is not None and owner.kind is ScopeKind.CLASS else None

    def _constructor_members(
        self, scope: IRScopeUnit, sources: set[SlotId]
    ) -> ImmutableMap[str, _Value] | None:
        return solver_constructors_oop._constructor_members(self, scope, sources)

    def _constructor_initializer(
        self, scope: IRScopeUnit, stmt: IRCallStmt, getters: set[str], sources: set[SlotId]
    ) -> bool:
        return solver_constructors_oop._constructor_initializer(self, scope, stmt, getters, sources)

    def _constructor_literal_typeerror(
        self, scope: IRScopeUnit, stmt: IRCallStmt, sources: set[SlotId]
    ) -> bool:
        return solver_constructors_oop._constructor_literal_typeerror(self, scope, stmt, sources)

    def _live_typeerror_site(self, proof: InclusionConstraint, sources: set[SlotId]) -> bool:
        return solver_constructors_oop._live_typeerror_site(self, proof, sources)

    def _constructor_hook_atom(self, stmt: IRStmt) -> AtomId | None:
        return solver_constructors_oop._constructor_hook_atom(self, stmt)

    def _constructor_property(
        self, scope: IRScopeUnit, stmt: IRCallStmt, getters: set[str], sources: set[SlotId]
    ) -> bool:
        return solver_constructors_oop._constructor_property(self, scope, stmt, getters, sources)

    def _module_constructor_clean(self, scope: IRScopeUnit) -> bool:
        return solver_constructors_oop._module_constructor_clean(self, scope)

    def _stable_property_environment(self, scope: IRScopeUnit) -> bool:
        return solver_constructors_oop._stable_property_environment(self, scope)

    def _class_has_static_prefix(self, scope: IRScopeUnit) -> bool:
        if self._scopes.get(scope.scope_id) is not scope:
            return solver_constructors_oop._class_has_static_prefix(self, scope)
        if scope.scope_id not in self._class_prefixes:
            self._class_prefixes[scope.scope_id] = solver_constructors_oop._class_has_static_prefix(self, scope)
        return self._class_prefixes[scope.scope_id]

    def _constructor_layout(
        self, cls: AtomId, bases: tuple[AtomId, ...], sources: set[SlotId]
    ) -> ClassLayout | None:
        return solver_constructors_oop._constructor_layout(self, cls, bases, sources)

    def _super_environment_guard(self) -> bool:
        if (
            self._options.mro_and_descriptor_mode is MRODescriptorMode.DISABLED
            or self._class_namespace_reflection
            or not _CLASS_MUTATIONS.isdisjoint(self._attribute_writes)
        ):
            return False
        modules = self._sym_index.all_module_qualnames()
        return "builtins" not in modules and not any(map(self._mro_module_tampered, modules))

    def _project_super_operations(self, dormant: frozenset[ScopeId]) -> None:
        if not self._super_operations or not self._super_environment_guard():
            return
        for scope, stmt in self._super_operations:
            if scope.scope_id in dormant:
                continue
            class_slot = self._variable(scope, stmt.current_cls_var)
            receiver_slot = self._variable(scope, stmt.self_or_cls_var)
            resolved = self._super_proxy(stmt.stmt_id, class_slot, receiver_slot)
            if resolved is not None:
                value, producers = resolved
                self._derive(self._variable(scope, stmt.target), value, *producers)

    def _super_proxy(
        self, site: StmtId, class_slot: SlotId, receiver_slot: SlotId
    ) -> tuple[_Value, tuple[SlotId, ...]] | None:
        defining = _single_closed_atom(self._slot(class_slot))
        receiver = _single_closed_atom(self._slot(receiver_slot))
        if defining is None or receiver is None:
            return None
        kind = self._intern.get_atom(receiver).kind
        runtime = receiver if kind is AtomKind.CLASS else self._constructed_instances.get(receiver)
        if runtime is None:
            return None
        bases, producers = self._class_graph(runtime)
        order, opened = compute_c3_mro(runtime, bases)
        if opened or defining not in order:
            return None
        planner = OOPMROProcessor(self._intern, self._norm, self._options)
        for owner, parents in bases.items():
            planner.register_class(owner, ClassLayout(parents))
        if kind is AtomKind.INSTANCE:
            planner.register_receiver(receiver, runtime)
        value = planner.resolve_super_proxy(defining, _EXACT(receiver), self._intern, site=site)
        # Global opaque effects can still modify classes or a receiver during execution.
        return _call_provenance(value, False), (class_slot, receiver_slot, *producers)

    def _register_constructor_layouts(
        self, planner: OOPMROProcessor, cls: AtomId, sources: set[SlotId]
    ) -> bool:
        return solver_constructors_oop._register_constructor_layouts(self, planner, cls, sources)

    def _implicit_return(self, target: IRScopeUnit) -> bool:
        return solver_constructors_oop._implicit_return(self, target)

    @staticmethod
    def _constructor_arguments_empty(item: InclusionConstraint) -> bool | None:
        return solver_constructors_oop._constructor_arguments_empty(item)

    def _allocate_instance(self, call: _ConstructorCall, owner: AtomId) -> AtomId:
        return solver_constructors_oop._allocate_instance(self, call, owner)

    def _activate_constructor(
        self,
        call: _ConstructorCall,
        hook: AtomId,
        owner: AtomId,
        exact: bool,
        phase: ConstructorPhase,
    ) -> _Value:
        return solver_constructors_oop._activate_constructor(self, call, hook, owner, exact, phase)

    def _dispatch_constructor(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        *,
        final: bool,
        exact: bool,
        heap_context: ContextId | None = None,
    ) -> _CallTransfer:
        if item.src_slot in getattr(self.contracts, "_scoped_calls", {}):
            if scoped.active(self, item) is not None:
                return scoped.dispatch(self, item, desc, final=final, exact=exact)
        return solver_constructors_oop._dispatch_constructor(
            self, item, desc, final=final, exact=exact, heap_context=heap_context
        )

    def _record_completed_initializers(self, call: _ConstructorCall, result: _Value) -> None:
        solver_constructors_oop._record_completed_initializers(self, call, result)

    def _dispatch_call(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        pos: tuple[SlotId, ...],
        *,
        final: bool,
        exact: bool,
    ) -> _CallTransfer:
        name, kind = desc.qualname, desc.kind
        if (item.scope_id, item.stmt_id) in self._async_iteration_sites:
            return self._dispatch_async_iteration(item, desc, exact=exact)
        target = self._by_name.get(name)
        if kind is AtomKind.BUILTIN_FUNC:
            return self._dispatch_builtin(item, desc, pos, exact=exact)
        if (body := self._context_factories.get(desc)) is not None:
            return self._dispatch_function(
                item, self._scopes[body], None, final=final, exact=exact, wrapped=True
            )
        if (creation := self._partial_factories.get(desc)) is not None:
            return self._dispatch_partial(item, desc, creation, final=final, exact=exact)
        if target is not None and kind in {AtomKind.FUNCTION, AtomKind.BOUND_METHOD}:
            return self._dispatch_function(
                item, target, desc.receiver_atom, final=final, exact=exact
            )
        if kind is AtomKind.CLASS and target is not None and target.kind is ScopeKind.CLASS:
            self._record_external_scope(item, target.scope_id, final)
            return self._dispatch_constructor(item, desc, final=final, exact=exact)
        return _CallTransfer(self._open(item.stmt_id), callee_resolved=False, opaque_effect=True)

    def _dispatch_async_iteration(
        self, item: InclusionConstraint, desc: AtomDescriptor, *, exact: bool
    ) -> _CallTransfer:
        if exact and desc.qualname in _ASYNC_GENERATOR_METHODS:
            hook = desc.qualname.rpartition(".")[2]
            native = self._native_async_generator_call(item, desc, hook)
            if native is not None:
                return native
        return _CallTransfer(self._open(item.stmt_id), callee_resolved=False, opaque_effect=True)

    def _dispatch_builtin(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        pos: tuple[SlotId, ...],
        *,
        exact: bool,
    ) -> _CallTransfer:
        hook = self._context_hook(item, desc, pos)
        if hook is not None:
            return hook
        iterator = self._iterator_hook(item, desc, exact=exact)
        if iterator is not None:
            return iterator
        if exact:
            self._resume_builtin_generator_expression(item, desc)
        explicit = self._explicit_iteration(item, desc, pos, exact=exact)
        if explicit is not None:
            return explicit
        native = self._native_builtin_call(item, desc, pos, exact=exact)
        if native is not None:
            return native
        if desc.qualname == "builtins.zip" and (zipped := self._zip_factory(item, desc, pos)):
            return zipped
        rule = self._builtins.lookup(desc.qualname)
        if rule.kind is summaries.BuiltinTransferKind.CONTEXTMANAGER:
            return self._context_decorator(item, exact)
        known = rule.kind is not summaries.BuiltinTransferKind.UNMODELED_NATIVE_EXT
        value = self._builtin(item, rule, pos)
        if desc.qualname in ("builtins.str", "builtins.iter"):
            result = solver_descriptors.builtin(self, item, desc.qualname, pos, exact)
            value = value.join(result, self._norm)
        if self._stage_one and exact:
            proven = normal_builtins.scalar_result(self, item, rule)
            if proven is not None:
                self._scalar_sites.add(item.stmt_id)
                value = proven
        return _CallTransfer(value, callee_resolved=known, opaque_effect=True)

    def _native_builtin_call(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        pos: tuple[SlotId, ...],
        *,
        exact: bool,
    ) -> _CallTransfer | None:
        if (
            desc.qualname == _PARTIAL_FACTORY
            and self._builtins.lookup(desc.qualname).kind is summaries.BuiltinTransferKind.PARTIAL
        ):
            return self._partial_factory(item, desc)
        if not exact:
            return None
        if desc.qualname == "builtins.super":
            return self._builtin_super(item, desc)
        if desc.qualname == "builtins.list.append":
            return self._list_literal_append(item, desc.receiver_atom, pos)
        if desc.qualname in _DICT_VIEW_CALLS and not pos and not item.kw_arg_slots:
            return self._native_dict_view(item, desc)
        if desc.qualname in _ASYNC_GENERATOR_METHODS:
            member = desc.qualname.rpartition(".")[2]
            return self._native_async_generator_call(item, desc, member)
        return None

    def _builtin_super(
        self, item: InclusionConstraint, desc: AtomDescriptor
    ) -> _CallTransfer | None:
        if item.kw_arg_slots or not self._sole_canonical_builtin(item.src_slot, desc):
            return None
        if not item.pos_arg_slots:
            if (
                self._options.mro_and_descriptor_mode is not MRODescriptorMode.DISABLED
                and "builtins" not in self._sym_index.all_module_qualnames()
                and "__bases__" not in self._attribute_writes
                and "__class__" not in self._attribute_writes
            ):
                resolved = self._zero_arg_super_proxy(item)
                if resolved is not None:
                    value, producers = resolved
                    result = value.join(self._open(item.stmt_id), self._norm)
                    return _CallTransfer(result, producers, opaque_effect=True)
            return None
        if not self._super_environment_guard():
            return None
        match item.pos_arg_slots:
            case [(class_slot, False), (receiver_slot, False)]:
                resolved = self._super_proxy(item.stmt_id, class_slot, receiver_slot)
                if resolved is not None:
                    value, producers = resolved
                    result = value.join(self._open(item.stmt_id), self._norm)
                    return _CallTransfer(result, producers, opaque_effect=True)
        return None

    def _zero_arg_super_proxy(
        self, item: InclusionConstraint
    ) -> tuple[_Value, tuple[SlotId, ...]] | None:
        caller_u = self._scopes.get(item.scope_id)
        if caller_u is None or caller_u.parent_scope_id is None or caller_u.param_sig is None:
            return None
        cls_u = self._scopes.get(caller_u.parent_scope_id)
        if cls_u is None or cls_u.kind is not ScopeKind.CLASS:
            return None
        params = (*caller_u.param_sig.posonly_params, *caller_u.param_sig.pos_or_kw_params)
        if not params:
            return None
        defining = self._sym_index.resolve_qualname(cls_u.qualname)
        if defining is None or self._intern.get_atom(defining).kind is not AtomKind.CLASS:
            return None
        receiver_slot = self._variable(caller_u, params[0])
        recv_val = self._slot(receiver_slot)
        known_recvs = tuple(recv_val.all_known_atoms())
        if len(known_recvs) != 1:
            return None
        receiver = AtomId(known_recvs[0])
        rdesc = self._intern.get_atom(receiver)
        if rdesc.kind is AtomKind.CLASS:
            runtime = receiver
        elif rdesc.kind is AtomKind.INSTANCE:
            runtime = self._constructed_instances.get(receiver)
            if runtime is None and rdesc.class_qualname:
                runtime = self._sym_index.resolve_qualname(rdesc.class_qualname)
        else:
            return None
        if runtime is None:
            return None
        bases, producers = self._class_graph(runtime)
        if defining not in self.resolve_class_mro(runtime, guarded_bases=bases):
            return None
        planner = OOPMROProcessor(self._intern, self._norm, self._options)
        for owner, parents in bases.items():
            planner.register_class(owner, ClassLayout(parents))
        if rdesc.kind is AtomKind.INSTANCE:
            planner.register_receiver(receiver, runtime)
        value = planner.resolve_super_proxy(defining, _EXACT(receiver), self._intern, site=item.stmt_id)
        return _call_provenance(value, False), (receiver_slot, *producers)

    def _native_dict_view(
        self, item: InclusionConstraint, desc: AtomDescriptor
    ) -> _CallTransfer | None:
        owner = desc.receiver_atom
        if (
            owner is None
            or owner not in self._native_dictionary_births
            or not item.iterator_declarations_inert
            or self._class_namespace_reflection
            or (item.scope_id, item.stmt_id) not in self._explicit_calls
        ):
            return None
        name = desc.qualname.rpartition(".")[2]
        producers = self._native_method_producers(item, desc, owner, name)
        if producers is None:
            return None
        effect = self._containers.handle_container_method(item.stmt_id, owner, name, ())
        inherited = _Value(omega_open=self._slot(item.src_slot).omega_open)
        result = effect.normal.join(inherited, self._norm)
        return _CallTransfer(result, producers, opaque_effect=True)

    def _native_async_generator_call(
        self, item: InclusionConstraint, desc: AtomDescriptor, member: str
    ) -> _CallTransfer | None:
        return solver_calls_async._native_async_generator_call(self, item, desc, member)

    def _async_hook_producers(
        self, item: InclusionConstraint, owner: AtomId, hook: str
    ) -> tuple[SlotId, SlotId] | None:
        return solver_calls_async._async_hook_producers(self, item, owner, hook)

    def _has_exact_alternative(self, slot: SlotId, atom: AtomId) -> bool:
        value = self._slot(slot)
        return len(value.v_exact) == 1 and value.v_exact.contains(atom) and not value.v_heur

    def _native_method_producers(
        self, item: InclusionConstraint, desc: AtomDescriptor, owner: AtomId, name: str
    ) -> tuple[SlotId, SlotId] | None:
        callee = item.src_slot
        method = self._intern.intern_atom(desc)
        seen: set[SlotId] = set()
        while (
            callee is not None
            and callee not in seen
            and self._has_exact_alternative(callee, method)
        ):
            seen.add(callee)
            slot = self._intern.get_slot(callee)
            if slot.kind is SlotKind.PRODUCER_ANCHOR:
                return self._native_method_load(item.scope_id, callee, owner, name)
            callee = self._native_method_copy_source(callee)
        return None

    def _native_method_copy_source(self, slot: SlotId) -> SlotId | None:
        incoming = self.incoming_producers(slot)
        if len(incoming) != 1:
            return None
        (source,) = incoming
        active = any(
            edge.dst == slot
            and edge.cert_id is None
            and edge.kind in (EdgeKind.BASE_INCLUSION, EdgeKind.DEFAULT_COARSE_SUB)
            for edge in self._out_edges.get(source, ())
        )
        return source if active else None

    def _native_method_load(
        self, scope_id: ScopeId, anchor: SlotId, owner: AtomId, name: str
    ) -> tuple[SlotId, SlotId] | None:
        descriptor = self._intern.get_slot(anchor)
        site = StmtId(descriptor.owner_id)
        expected = make_anchor_slot_desc(site)
        if self._statement_scopes.get(site) != scope_id or descriptor != expected:
            return None
        scope = self._scopes[scope_id]
        stmt = next((entry for entry in scope.stmts if entry.stmt_id == site), None)
        if not isinstance(stmt, IRLoadAttr) or stmt.attr_name != name:
            return None
        receiver = self._variable(scope, stmt.base_var)
        if self._has_exact_alternative(receiver, owner) and receiver in self.incoming_producers(
            anchor
        ):
            return anchor, receiver
        return None

    def _list_literal_append(
        self, item: InclusionConstraint, owner: AtomId | None, args: tuple[SlotId, ...]
    ) -> _CallTransfer | None:
        if (
            owner is None
            or not self._is_list_literal(owner)
            or len(args) != 1
            or item.kw_arg_slots
            or item.pos_arg_slots[0][1]
        ):
            return None
        effect = self._containers.handle_container_method(
            item.stmt_id, owner, "append", (self._slot(args[0]),)
        )
        for destination, value in effect.writes:
            self._derive(self._intern.intern_slot(destination), value, item.src_slot, *args)
        return _CallTransfer(effect.normal, opaque_effect=True)

    def _publish_call(
        self,
        item: InclusionConstraint,
        desc: AtomDescriptor,
        transfer: _CallTransfer,
        args: tuple[SlotId, ...],
        exact: bool,
        final: bool,
    ) -> None:
        if final and item.synthetic_entry:
            self._external_roots.update(map(AtomId, transfer.value.all_known_atoms()))
        if transfer.callee_resolved or (
            desc.kind in {AtomKind.BUILTIN_FUNC, AtomKind.CLASS}
            and (item.scope_id, item.stmt_id) not in self._async_iteration_sites
        ):
            self._record_call(item, desc.qualname, exact)
        result = _call_provenance(transfer.value, exact and not self._frames.conditional(item))
        self._derive(item.dst_slot, result, item.src_slot, *transfer.producers, *args)

    def _record_external_scope(
        self, item: InclusionConstraint, target: ScopeId, final: bool
    ) -> None:
        if final and item.synthetic_entry:
            self._caller_closure.mark_scope_escaped_or_open_callee(target)

    def _record_final_caller(
        self,
        item: InclusionConstraint,
        target: ScopeId,
        plan: BindingPlan | OpenCallBinding,
        exact: bool,
    ) -> None:
        opened = isinstance(plan, OpenCallBinding) or plan.has_open_args
        closed = exact and not self._frames.conditional(item) and self._slot(item.src_slot).is_closed_exact()
        self._caller_closure.record_resolved_call_edge(
            item.scope_id, item.stmt_id, target, opened, callee_closed_exact=closed
        )

    def _entry_target_known(self, item: InclusionConstraint, values: _Value) -> bool:
        if not item.synthetic_entry:
            return True
        # This port describes a caller outside the project with a known source target.
        ports = map(self._intern.get_port, map(PortId, values.omega_open))
        return (
            bool(values.v_exact)
            and not values.relies_on_heuristic()
            and all(
                port.kind is OpenPortKind.EXT_OPEN_TOP
                and port.site_stmt_id == item.stmt_id
                and port.target_atom is not None
                and values.v_exact.contains(port.target_atom)
                for port in ports
            )
        )

    def _record_call_evidence(
        self, item: InclusionConstraint, evidence: CallSiteEvidence, entry_target_known: bool
    ) -> None:
        site = item.scope_id, item.stmt_id
        table = self._call_evidence
        if item.synthetic_entry:
            table = self._entry_evidence
            self._unresolved_entry_dispatch |= not entry_target_known
            evidence = CallSiteEvidence(False, True, evidence.binding_errors)
        table[site] = table.get(site, CallSiteEvidence(True, False)).join(evidence)

    def _call(self, item: InclusionConstraint, final: bool) -> None:
        if item.src_slot in getattr(self.contracts, "_scoped_calls", {}):
            issued = scoped.active(self, item)
            if issued is None or not issued.write.frame_current(self):
                return
            value = self._slot(item.src_slot)
            if value.v_heur or value.v_exact != issued.write.exact.v_exact or not value.omega_open:
                return
        if not self._frames.live(item):
            return
        if (
            item.generator_body is not None
            and (item.scope_id, item.stmt_id) not in self._async_iteration_sites
        ):
            self._allocate_generator_expression(item)
            if final:
                self._record_call_evidence(item, CallSiteEvidence(False, True), False)
            return
        if self._options.expand_starred_generators and self._deferred_generator_expressions:
            starred_generators_v31.expand(self, item)
        if site := self._operator_sites.get(item.stmt_id):
            operator_invocation_v31.dispatch(self, item, site, final)
        values = self._slot(item.src_slot)
        if item.src_slot in self.contracts.by_call and not self._frames.conditional(item):
            values = self.contracts.dispatch(self, item.src_slot, values)
        pos = tuple(slot for slot, _ in item.pos_arg_slots)
        args = pos + tuple(slot for _, slot in item.kw_arg_slots)
        closed = bool(values.v_exact) and values.is_closed_exact()
        opaque = not closed
        entry_target_known = self._entry_target_known(item, values)
        errors: set[CallBindingError] = set()
        may_enter = not closed
        for atom in map(AtomId, values.all_known_atoms()):
            desc = self._intern.get_atom(atom)
            exact = values.v_exact.contains(atom) and not self._frames.conditional(item)
            transfer = self._dispatch_call(item, desc, pos, final=final, exact=exact)
            entry_target_known &= transfer.callee_resolved
            errors.update(transfer.binding_errors)
            if transfer.no_normal_flow:
                continue
            may_enter = True
            self._publish_call(item, desc, transfer, args, exact, final)
            closed &= transfer.callee_resolved
            opaque |= transfer.opaque_effect
        if final:
            self._record_call_evidence(
                item, CallSiteEvidence(closed, opaque, frozenset(errors)), entry_target_known
            )
            self._collect_external_arguments(opaque, args)
        if may_enter:
            self._open_call_result(item, args, values, final)

    def _collect_external_arguments(self, opaque: bool, args: tuple[SlotId, ...]) -> None:
        if opaque:
            for slot in args:
                self._external_roots.update(map(AtomId, self._slot(slot).all_known_atoms()))

    def _open_call_result(
        self, item: InclusionConstraint, args: tuple[SlotId, ...], values: _Value, final: bool
    ) -> None:
        dst = item.dst_slot
        if dst is not None and (
            not values.is_closed_exact()
            or (final and (values == _BOTTOM or self._slot(dst) == _BOTTOM))
        ):
            self._derive(dst, self._open(item.stmt_id), item.src_slot, *args)

    def solve_to_fixpoint(self) -> int:
        """Drain structural deltas and re-evaluate conditional effects."""
        steps = solver_worklist._solve_to_fixpoint(self)
        while stale := self.contracts.expired(self):
            for cert in stale:
                self._remove_certificate(cert)
            steps += solver_worklist._solve_to_fixpoint(self)
        return steps

    def _record_settlement(self, epoch: int) -> None:
        if epoch != self._tamper_indexer.current_epoch():
            return
        if all(
            record.fingerprint is _EMPTY_FP or record.fingerprint.tamper_epoch == epoch
            for record in self._cert_index.values()
        ):
            self._publication = epoch, object()

    def settled_publication(self) -> object | None:
        """Return an opaque identity for the current solved revision, if available."""
        if not self._settled or self._budget_exhausted:
            return None
        publication = self._publication
        if publication is not None and publication[0] == self._tamper_indexer.current_epoch():
            return publication[1]
        return None

    def active_anchor_redirects(self) -> tuple[ActiveAnchorRedirect, ...]:
        """Return installed ownership, including during a pending solve."""
        return tuple(
            redirect
            for _, record in sorted(self._cert_index.items())
            for _, redirect in sorted(record.redirects.items())
        )

    def _refresh_call_evidence(self, dormant: frozenset[ScopeId]) -> None:
        self._call_evidence.clear()
        self._decorator_projections.clear()
        self._entry_evidence.clear()
        self._class_init_bindings.clear()
        self._caller_closure = ScopeCallerClosureTable()
        self._external_roots.clear()
        self._unresolved_entry_dispatch = False
        for scope in self._deferred_generator_expressions:
            self._caller_closure.mark_scope_escaped_or_open_callee(scope)
        for scope in self.open_library_scopes:
            self._caller_closure.mark_scope_escaped_or_open_callee(scope)
        for item in self._dynamic:
            if item.kind is ConstraintKind.CALL and item.scope_id not in dormant:
                self._call(item, final=True)
        self._mark_external_escapes()
        self._refresh_property_calls()

    def _mark_external_escapes(self) -> None:
        if not self._external_roots:
            return
        heap: dict[AtomId, set[AtomId]] = {}
        for slot, value in self._vals.items():
            if slot >= self._intern.slot_count():
                continue
            desc = self._intern.get_slot(slot)
            if (value.v_exact or value.v_heur) and desc.kind in {
                SlotKind.FIELD_ANY,
                SlotKind.FIELD_CONST,
                SlotKind.TUPLE_IDX,
            }:
                heap.setdefault(AtomId(desc.owner_id), set()).update(
                    map(AtomId, value.all_known_atoms())
                )
        self._caller_closure.mark_external_escape(
            sorted(self._external_roots),
            partial(self._escape_neighbors, heap),
            self._intern,
            self._escaped_callable_scope,
        )

    def _escape_neighbors(self, heap: dict[AtomId, set[AtomId]], owner: AtomId) -> set[AtomId]:
        neighbors = heap.get(owner, set())
        desc = self._intern.get_atom(owner)
        if desc.kind is AtomKind.PARTIAL_CALLABLE and desc.receiver_atom is not None:
            return neighbors | {desc.receiver_atom}
        return neighbors

    def _escaped_callable_scope(self, atom: AtomId) -> ScopeId | None:
        desc = self._intern.get_atom(atom)
        if desc.kind not in {AtomKind.FUNCTION, AtomKind.BOUND_METHOD, AtomKind.CLASS}:
            return None
        scope = self._by_name.get(desc.qualname)
        return None if scope is None else scope.scope_id

    def _refresh_property_calls(self) -> None:
        # A positively dispatched getter can lose its proof as other inputs settle.
        self._property_calls.clear()
        plan = self._post_suite_property
        if plan is None:
            return
        for item in self._dynamic:
            if (
                item.kind is ConstraintKind.LOAD_ATTR
                and item.stmt_id in plan.allocations
                and item.dst_slot is not None
                and self._intern.get_slot(item.dst_slot).kind is not SlotKind.CALL_TARGET_ANCHOR
            ):
                for receiver in self._slot(item.src_slot).v_exact:
                    self._read_post_suite_property(item, AtomId(receiver), publish=True)

    def _end_pass(self) -> bool:
        return solver_worklist._end_pass(self)

    def _drain_worklist(self, steps: int) -> int:
        if self._worklist and self._ordering.incidence_changed:
            producers = self._incoming_sources if self._ordering.native_incidence else None
            self._ordering.refresh(self._out_edges, self._dependencies, producers)
            self._ordering.incidence_changed = False
        dirty = getattr(self, "_dirty_slots", None)
        if dirty is None:
            dirty = set()
            self._dirty_slots = dirty
        while self._worklist and steps < self._options.max_solver_steps:
            src = self._ordering.take(self._worklist, self._in_queue, self._consumer_scope)
            self._in_queue.remove(src)
            dirty.add(src)
            if self._intern.get_slot(src).kind not in {SlotKind.VAR, SlotKind.PARAM, SlotKind.PRODUCER_ANCHOR, SlotKind.CALL_TARGET_ANCHOR}:
                self._heap_dirty = True
            steps += 1
            for edge in self._out_edges.get(src, ()):
                self._join_into(edge.dst, self._slot(src))
        return steps

    def _slot_scope(self, slot: SlotId) -> ScopeId:
        return solver_worklist._slot_scope(self, slot)

    def _consumer_scope(self, source: SlotId) -> ScopeId:
        return solver_worklist._consumer_scope(self, source)

    def redirect_producer_anchor(
        self,
        anchor: SlotId,
        host_scope: ScopeId,
        verified_sources: Sequence[SlotId],
        direct_val: lattice.ProductLatticeVal,
        cert_id: CertId,
        fp: DependencyFingerprint,
        is_closed_exact: bool,
        all_callers_covered: bool,
    ) -> bool:
        """Temporarily replace coarse production under a closed certificate."""
        return solver_invalidation._redirect_producer_anchor(
            self, anchor, host_scope, verified_sources, direct_val, cert_id, fp, is_closed_exact, all_callers_covered
        )

    def _suspend_coarse_producers(self, anchor: SlotId) -> None:
        solver_invalidation._suspend_coarse_producers(self, anchor)

    def _rederive(self, seeds: Sequence[SlotId]) -> None:
        solver_invalidation._rederive(self, seeds)

    def _remove_certificate(self, cert_id: CertId) -> None:
        solver_invalidation._remove_certificate(self, cert_id)

    def _remove_owned_edge(self, src: SlotId, edge: ActiveEdge) -> None:
        solver_invalidation._remove_owned_edge(self, src, edge)

    def _remove_active_edge(self, edge: ActiveEdge) -> None:
        solver_invalidation._remove_active_edge(self, edge)

    def invalidate_certificate(self, cert_id: CertId) -> None:
        """Remove owned facts and edges, restore coarse edges, and rederive."""
        solver_invalidation._invalidate_certificate(self, cert_id)

    def is_in_unsettled_budget_cone(self, slot: SlotId) -> bool:
        """Return whether slot lies in the residual worklist forward cone after budget cutoff."""
        return self._budget_exhausted and slot in self._budget_unsettled_cone

    def cone_isolated_slot_val(self, slot: SlotId) -> lattice.ProductLatticeVal:
        """Return settled slot value outside the residual budget cone, or truncated value inside it."""
        if self._budget_exhausted and slot not in self._budget_unsettled_cone:
            return self._slot(slot)
        return self.get_slot_val(slot)

    def propagate_incremental_delta(self, max_delta_steps: int = 25_000) -> int:
        """Drain newly added additive facts locally when global step budget was already exhausted."""
        return solver_worklist._propagate_incremental_delta(self, max_delta_steps)

    def framed_return(self, stmt_id: StmtId) -> _Value | None:
        """Use the call's own result where a merged callee summary would leak across callers."""
        anchor = self._frames.results.get(stmt_id)
        return None if anchor is None else self.get_slot_val(anchor)

    def get_slot_val(self, slot: SlotId) -> lattice.ProductLatticeVal:
        """Return the current value, or bottom for a slot with no producers."""
        value = self._slot(slot)
        peer = self._frames.public_peer(slot)
        if peer is not None:
            value = value.join(self._slot(peer), self._norm)
        if self._budget_exhausted:
            return value.join(
                self._open(_SOLVER_BUDGET_SITE, OpenPortKind.TRUNCATED_SLICE), self._norm
            )
        return value

    def incoming_producers(self, slot: SlotId) -> tuple[SlotId, ...]:
        """Return known structural and conditional producer identities."""
        counts = self._incoming_sources.get(slot)
        peer = self._frames.public_peer(slot)
        if peer is not None:
            return tuple(sorted({*(counts or ()), peer}))
        return tuple(sorted(counts)) if counts is not None else ()

    def callers_of_scope(self, scope_id: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
        """Return the currently resolved caller sites for the scope."""
        return tuple(sorted(self._callers.get(scope_id, ())))

    def _all_project_call_sites_closed(self) -> bool:
        # Until escape provenance is indexed per scope, an opaque effect may call any target.
        if not self._settled or self._unresolved_entry_dispatch:
            return False
        for site in self._call_evidence:
            evidence = self.call_site_evidence(*site)
            if not evidence.callee_closed or evidence.opaque_effect:
                return False
        return True

    def _module_call_sites_closed(self, mod_qual: str) -> bool:
        if not self._settled or self._unresolved_entry_dispatch:
            return False
        for caller_sid, stmt_id in self._call_evidence:
            caller_u = self._scopes.get(caller_sid)
            if caller_u is not None and caller_u.module_qualname == mod_qual:
                ev = self.call_site_evidence(caller_sid, stmt_id)
                if not ev.callee_closed or ev.opaque_effect:
                    return False
        return True

    def is_all_callers_closed(self, scope_id: ScopeId) -> bool:
        """Recognize module initialization and known closed caller sets."""
        unit = self._scopes.get(scope_id)
        module_init = unit is not None and unit.kind is ScopeKind.MODULE
        if self._budget_exhausted:
            return False
        if module_init:
            return True
        if scope_id in self._implicit_targets:
            return False
        known_callers = self._caller_closure.is_scope_callers_closed(scope_id)
        return known_callers and self._all_project_call_sites_closed()

    def closed_function_count(self) -> int:
        """Count distinct function scopes with closed callers in the settled graph."""
        if self._budget_exhausted or not self._all_project_call_sites_closed():
            return 0
        return sum(
            scope_id not in self._implicit_targets and self._caller_closure.is_scope_callers_closed(scope_id)
            for scope_id in self._callers
            if (unit := self._scopes.get(scope_id)) is not None and unit.kind is ScopeKind.FUNCTION
        )

    def call_site_evidence(self, scope_id: ScopeId, stmt_id: StmtId) -> CallSiteEvidence:
        """Return solved invocation evidence, conservatively opening unsolved sites."""
        if self._settled:
            site = scope_id, stmt_id
            evidence = self._call_evidence.get(site) or self._entry_evidence.get(site)
            if evidence is not None:
                return evidence
        return CallSiteEvidence(False, True)

    def class_init_binding_count(self) -> int:
        """Count settled, successful native initializers with complete named bindings."""
        if not self._settled or self._budget_exhausted:
            return 0
        return sum(
            len(bindings)
            for site, bindings in self._class_init_bindings.items()
            if (evidence := self._call_evidence.get(site)) is not None and evidence.callee_closed
        )

    def global_activation_counts(self) -> tuple[tuple[str, int], ...]:
        """Expose settled global analysis measurements to the session recorder."""
        return (
            ("class_init_bindings", self.class_init_binding_count()),
            ("per_scope_closed_funcs", self.closed_function_count()),
        )

    def _plain_class_definition(
        self, desc: AtomDescriptor, producers: list[SlotId] | None = None
    ) -> IRClassDef | None:
        definitions = self._class_defs.get(desc.qualname, ())
        if desc.kind is not AtomKind.CLASS or len(definitions) != 1:
            return None
        (definition,) = definitions
        if definition.decorator_vars:
            mod_u = self._by_name.get(desc.qualname.rpartition(".")[0])
            if mod_u is None:
                return None
            for dv in definition.decorator_vars:
                slot = self._variable(mod_u, dv)
                if producers is not None:
                    producers.append(slot)
                d_val = self._slot(slot)
                if not d_val.v_exact.is_empty() or d_val.omega_open.is_empty():
                    return None
        if definition.metaclass_var is not None or definition.keyword_vars:
            return None
        if self._sym_index.resolve_qualname(f"{desc.qualname}.__init_subclass__") is not None:
            return None
        return definition

    def _class_bases(
        self, cls: AtomId, builtin_object: AtomId, producers: list[SlotId]
    ) -> tuple[AtomId, ...] | None:
        if cls == builtin_object:
            return ()
        cls_desc = self._intern.get_atom(cls)
        if cls_desc.qualname.startswith("$ext_base:"):
            return (builtin_object,)
        if cls_desc.qualname not in self._class_defs and cls_desc.kind is AtomKind.CLASS:
            return (builtin_object,)
        definition = self._plain_class_definition(cls_desc, producers)
        if definition is None:
            return None
        bases = []
        for position in range(len(definition.base_vars)):
            label = encode_tuple_index_key(position)
            slot = self._intern.intern_slot(SlotDescriptor(SlotKind.TUPLE_IDX, cls, label))
            producers.append(slot)
            slot_val = self._slot(slot)
            base = _single_closed_atom(slot_val)
            if base is None:
                if len(slot_val.v_exact) == 1 and self._intern.get_atom(AtomId(next(iter(slot_val.v_exact)))).kind is AtomKind.CLASS:
                    base = AtomId(next(iter(slot_val.v_exact)))
                elif slot_val.v_exact.is_empty() and not slot_val.omega_open.is_empty():
                    base = self._intern.intern_atom(
                        AtomDescriptor(AtomKind.CLASS, f"$ext_base:{cls_desc.qualname}:{position}")
                    )
                else:
                    return None
            bases.append(base)
        return tuple(bases) or (builtin_object,)

    def _mro_is_stable(self) -> bool:
        if not self._settled or self._unresolved_entry_dispatch:
            return False
        if any(item.opaque_effect for item in self._call_evidence.values()):
            return False
        if "__bases__" in self._attribute_writes:
            return False
        modules = self._sym_index.all_module_qualnames()
        return "builtins" not in modules and not any(map(self._mro_module_tampered, modules))

    def _mro_module_tampered(self, module: str) -> bool:
        return (
            self._tamper_indexer.has_sys_modules_write(module)
            or self._tamper_indexer.has_escaped_globals(module)
            or bool(self._tamper_indexer.get_dyn_attr_write_sites(module))
        )

    def declared_override_family(self, owners: set[AtomId]) -> bool:
        """Check a common selected declaration before adding heuristic alternatives.

        This is positive compatibility evidence only. No C3 result here closes a port.
        """
        if not 2 <= len(owners) <= 3:
            return False
        candidates = set(owners)
        for atom in owners:
            if self._intern.get_atom(atom).kind is not AtomKind.CLASS:
                return False
            bases, _ = self._class_graph(atom)
            order, _ = compute_c3_mro(atom, bases)
            candidates.intersection_update(order)
        return bool(candidates)

    def resolve_class_mro(
        self, cls_atom: AtomId, *, guarded_bases: Mapping[AtomId, tuple[AtomId, ...]] | None = None
    ) -> tuple[AtomId, ...]:
        """Linearize settled bases or a guarded operation's dependency-tracked bases."""
        if guarded_bases is None:
            if not self._mro_is_stable():
                return ()
            guarded_bases, _ = self._class_graph(cls_atom)
        order, opened = compute_c3_mro(cls_atom, guarded_bases)
        return () if opened else order

    def _class_graph(
        self, cls_atom: AtomId
    ) -> tuple[dict[AtomId, tuple[AtomId, ...]], tuple[SlotId, ...]]:
        return self._known_bases.read(self, cls_atom)

    def _build_class_graph(
        self, cls_atom: AtomId
    ) -> tuple[dict[AtomId, tuple[AtomId, ...]], tuple[SlotId, ...]]:
        builtin_object = self._intern.intern_atom(AtomDescriptor(AtomKind.CLASS, "builtins.object"))
        producers: list[SlotId] = []
        graph: dict[AtomId, tuple[AtomId, ...]] = {}
        pending = [cls_atom]
        while pending:
            current = pending.pop()
            if current in graph:
                continue
            bases = self._class_bases(current, builtin_object, producers)
            if bases is None:
                return {}, tuple(producers)
            graph[current] = bases
            pending.extend(bases)
        return graph, tuple(producers)

    def call_edges(self) -> tuple[protocols.RawCallEdgeDTO, ...]:
        """Deduplicate names across statements only after local support resolution."""
        return call_support_v31.aggregate(self)

    def call_edges_by_statement(self) -> tuple[tuple[StmtId, protocols.RawCallEdgeDTO], ...]:
        """Return effective support for all primary calls and nested effects."""
        return call_support_v31.by_statement(self)

    def raw_call_edges_by_statement(self) -> tuple[tuple[StmtId, protocols.RawCallEdgeDTO], ...]:
        """Retain the derivation journal for auditing the effective view."""
        return call_support_v31.by_statement(self, raw=True)

    def call_targets_by_statement(self) -> tuple[tuple[StmtId, protocols.RawCallEdgeDTO], ...]:
        """Return syntactic callees without independently witnessed nested effects."""
        return call_support_v31.by_statement(self, primary=True)

    def call_effects_by_statement(self) -> tuple[tuple[StmtId, protocols.RawCallEdgeDTO], ...]:
        """Return the subset of supplemental calls dispatched inside a builtin."""
        return call_support_v31.nested_effects(self)

    def _settled_property_calls(self) -> dict[StmtId, set[protocols.RawCallEdgeDTO]]:
        revision = self.settled_publication()
        if revision is None:
            return {}
        witnesses = self.contracts.current_calls(self)
        if witnesses is None or witnesses.revision is not revision:
            return self._property_calls
        out = {k: set(v) for k, v in self._property_calls.items()}
        for site, edge in witnesses.edges:
            out.setdefault(site, set()).add(edge)
        return out
