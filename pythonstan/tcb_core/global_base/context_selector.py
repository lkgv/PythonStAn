"""Select bounded, session-interned call and allocation contexts."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from enum import IntEnum, auto
from fnmatch import fnmatchcase
from types import MappingProxyType
from typing import Final, NewType

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.ir_nodes import (
    IRCallStmt,
    IRCopyVar,
    IRFuncDef,
    IRReturnStmt,
    IRScopeUnit,
    IRYieldStmt,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import ROOT_CTX_ID, AtomId, SessionInternTable
from pythonstan.tcb_core.options import (
    ContextPolicyKind,
    KeywordContextMode,
    PointerAnalysisOptions,
    SemanticRole,
)

ContextId = NewType("ContextId", int)
_Policy = ContextPolicyKind


class ProvenanceContext(IntEnum):
    """The bit identifies the incoming provenance, independently of heap sensitivity."""

    CLOSED_EXACT = 0
    SPECULATIVE_OR_OPEN = 1


class _Dimension(IntEnum):
    CALL = auto()
    OBJECT = auto()
    CLASS = auto()
    RECEIVER = auto()
    PARAMETER = auto()
    KEYWORDS = auto()


_PROFILE: Final[Mapping[ContextPolicyKind, tuple[tuple[_Dimension, int], ...]]] = MappingProxyType(
    {
        _Policy.INSENSITIVE: (),
        _Policy.CALL_1: ((_Dimension.CALL, 1),),
        _Policy.CALL_2: ((_Dimension.CALL, 2),),
        _Policy.CALL_3: ((_Dimension.CALL, 3),),
        _Policy.OBJ_1: ((_Dimension.OBJECT, 1),),
        _Policy.OBJ_2: ((_Dimension.OBJECT, 2),),
        _Policy.OBJ_3: ((_Dimension.OBJECT, 3),),
        _Policy.TYPE_1: ((_Dimension.CLASS, 1),),
        _Policy.TYPE_2: ((_Dimension.CLASS, 2),),
        _Policy.TYPE_3: ((_Dimension.CLASS, 3),),
        _Policy.RECEIVER_1: ((_Dimension.RECEIVER, 1),),
        _Policy.RECEIVER_2: ((_Dimension.RECEIVER, 2),),
        _Policy.RECEIVER_3: ((_Dimension.RECEIVER, 3),),
        _Policy.PARAM_1: ((_Dimension.PARAMETER, 1),),
        _Policy.PARAM_2: ((_Dimension.PARAMETER, 2),),
        _Policy.PARAM_3: ((_Dimension.PARAMETER, 3),),
        _Policy.HYBRID_CALL1_OBJ1: ((_Dimension.CALL, 1), (_Dimension.OBJECT, 1)),
        _Policy.HYBRID_CALL2_OBJ1: ((_Dimension.CALL, 2), (_Dimension.OBJECT, 1)),
        _Policy.HYBRID_CALL1_OBJ2: ((_Dimension.CALL, 1), (_Dimension.OBJECT, 2)),
    }
)
_RECEIVER_HOOKS = frozenset({"__init__", "__new__", "__post_init__", "__enter__"})
_GLOB_MARKS = frozenset("*?[")


def _returns_nested_function(scope: IRScopeUnit) -> bool:
    """Recognize function returns through direct or copied variable bindings."""
    functions = {stmt.target_var for stmt in scope.stmts if isinstance(stmt, IRFuncDef)}
    if not functions:
        return False
    sources: dict[str, set[str]] = defaultdict(set)
    returns: list[str] = []
    for stmt in scope.stmts:
        if isinstance(stmt, IRCopyVar):
            sources[stmt.target].add(stmt.source)
        if isinstance(stmt, IRReturnStmt) and stmt.value_var is not None:
            returns.append(stmt.value_var)
    seen: set[str] = set()
    while returns:
        name = returns.pop()
        if name in functions:
            return True
        if name not in seen:
            seen.add(name)
            returns.extend(sources.get(name, ()))
    return False


def _returned_parameter(scope: IRScopeUnit) -> str | None:
    """Recognize a function that only copies and returns an incoming parameter."""
    sig = scope.param_sig
    if sig is None or any((scope.cell_bindings, scope.free_bindings, scope.global_vars)):
        return None
    match scope.stmts:
        case [*copies, IRReturnStmt(value_var=str() as returned)]:
            sources = {
                name: name
                for name in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
            }
            for step in copies:
                if not isinstance(step, IRCopyVar):
                    return None
                origin = sources.get(step.source)
                if origin is None or step.target not in scope.local_vars:
                    return None
                sources[step.target] = origin
            return sources.get(returned)
    return None


def _factory_allocation_site(scope: IRScopeUnit) -> StmtId | None:
    """Recognize a parameterless function that immediately returns a call result."""
    sig = scope.param_sig
    if sig is None or any(
        (
            sig.posonly_params,
            sig.pos_or_kw_params,
            sig.kwonly_params,
            sig.vararg_name,
            sig.kwarg_name,
            scope.cell_bindings,
            scope.free_bindings,
        )
    ):
        return None
    match scope.stmts:
        case [
            IRCallStmt(target=str() as allocated, pos_args=(), kw_args=()) as call,
            IRReturnStmt(value_var=returned),
        ] if allocated == returned:
            return call.stmt_id
    return None


class ContextSelector:
    """Own deterministic context selection for one session's immutable options."""

    def __init__(self, opts: PointerAnalysisOptions, intern: SessionInternTable) -> None:
        self._opts = opts
        self._intern = intern
        self._rules: dict[tuple[str, str], ContextPolicyKind] = {}
        self._suspending: set[ScopeId] = set()
        self._factory: dict[ScopeId, bool] = {}
        self._roles = dict(opts.fixpoint.roles) if opts.fixpoint else {}

    def role(self, unit: IRScopeUnit) -> SemanticRole | None:
        return self._roles.get(unit.qualname, self._roles.get(unit.qualname.removeprefix("src.")))

    @staticmethod
    def provenance(caller: int, exact: bool, target_closed: bool, args_closed: bool) -> ProvenanceContext:
        if caller or not exact or not target_closed or not args_closed:
            return ProvenanceContext.SPECULATIVE_OR_OPEN
        return ProvenanceContext.CLOSED_EXACT

    def root_context(self) -> ContextId:
        """Return the session's shared empty context."""
        return ContextId(ROOT_CTX_ID)

    def register_scope(self, parent: IRScopeUnit) -> tuple[str | None, StmtId | None]:
        """Register child suspension flags and return eligible context projections."""
        for definition in (stmt for stmt in parent.stmts if isinstance(stmt, IRFuncDef)):
            if any((definition.is_async, definition.is_generator, definition.is_coroutine)):
                self._suspending.add(definition.child_scope_id)
        if parent.kind is not ScopeKind.FUNCTION:
            return None, None
        factory = _factory_allocation_site(parent) if self._opts.heap_context_depth else None
        return _returned_parameter(parent), factory

    def _rule(self, scope: IRScopeUnit) -> ContextPolicyKind:
        match self.role(scope):
            case SemanticRole.BUILDER:
                return _Policy.OBJ_1
            case SemanticRole.ROUTER:
                return _Policy.CALL_1
            case SemanticRole.SINK:
                return _Policy.INSENSITIVE
        return self._configured_rule(scope)

    def _configured_rule(self, scope: IRScopeUnit) -> ContextPolicyKind:
        key = (scope.module_qualname, scope.qualname)
        if self._opts.method_context_rules and key not in self._rules:
            exact = wildcard = None
            for rule in self._opts.method_context_rules:
                if key == (rule.module, rule.qualname):
                    exact = rule.policy
                    break
                if (
                    wildcard is None
                    and _GLOB_MARKS.intersection(rule.module + rule.qualname)
                    and fnmatchcase(key[0], rule.module)
                    and fnmatchcase(key[1], rule.qualname)
                ):
                    wildcard = rule.policy
            self._rules[key] = exact or wildcard or self._opts.context_policy
        return self._rules.get(key, self._opts.context_policy)

    def _selective(self, scope: IRScopeUnit, receiver: AtomId | None) -> ContextPolicyKind:
        if scope.kind is not ScopeKind.FUNCTION:
            return _Policy.INSENSITIVE
        if receiver is not None and scope.qualname.rsplit(".", 1)[-1] in _RECEIVER_HOOKS:
            return _Policy.OBJ_1
        if scope.scope_id in self._suspending:
            return _Policy.CALL_1
        if scope.scope_id not in self._factory:
            self._factory[scope.scope_id] = any(
                isinstance(stmt, IRYieldStmt) for stmt in scope.stmts
            ) or _returns_nested_function(scope)
        return _Policy.CALL_1 if self._factory[scope.scope_id] else _Policy.INSENSITIVE

    def _token(self, dimension: _Dimension, *payload: int) -> int:
        # Negative token references distinguish them from the table's nonnegative IDs.
        return -1 - self._intern.intern_context((0, dimension, *payload))

    def _dimension(self, token: int) -> int | None:
        if token >= 0:
            return None
        return self._intern.get_context(-1 - token)[1]

    def _text(self, value: str) -> int:
        # Text keys use their own tag and avoid changing the scalar atom pool.
        return self._intern.intern_context((1, *map(ord, value)))

    def _seed(
        self,
        dimension: _Dimension,
        site: StmtId,
        receiver: AtomId | None,
        first_arg: AtomId | None,
    ) -> int | None:
        if dimension is _Dimension.CALL:
            return self._token(dimension, site)
        if dimension is _Dimension.PARAMETER:
            return self._token(dimension, first_arg) if first_arg is not None else None
        if receiver is None:
            return self._token(dimension, 0, site)
        if dimension is _Dimension.OBJECT:
            return self._token(dimension, 1, receiver)
        desc = self._intern.get_atom(receiver)
        if dimension is _Dimension.CLASS:
            return self._token(dimension, 1, self._text(desc.class_qualname or desc.qualname))
        if desc.alloc_stmt_id is None:
            return self._token(dimension, 0, site)
        return self._token(dimension, 1, desc.alloc_stmt_id)

    def _history(self, current: tuple[int, ...], dimension: _Dimension) -> tuple[int, ...]:
        return tuple(token for token in current if self._dimension(token) == dimension)

    def select_call_context(
        self,
        caller_ctx: ContextId,
        call_site: StmtId,
        callee_scope: IRScopeUnit,
        receiver_atom: AtomId | None,
        first_arg_atom: AtomId | None,
        kw_keys_sig: tuple[str, ...],
    ) -> ContextId:
        """Project caller history and append the selected callee's provenance."""
        policy = self._rule(callee_scope)
        if self.role(callee_scope) is SemanticRole.SINK:
            return self.root_context()
        if policy is _Policy.SELECTIVE_1OBJ_INIT:
            policy = self._selective(callee_scope, receiver_atom)
        current = self._intern.get_context(caller_ctx)
        tokens: list[int] = []
        profile = _PROFILE[policy]
        for dimension, depth in profile:
            history = self._history(current, dimension)
            missing_hybrid_receiver = (
                dimension is _Dimension.OBJECT and receiver_atom is None and len(profile) > 1
            )
            seed = (
                None
                if missing_hybrid_receiver
                else self._seed(dimension, call_site, receiver_atom, first_arg_atom)
            )
            if seed is not None:
                history += (seed,)
            tokens.extend(history[-depth:])
        sig = callee_scope.param_sig
        if (
            self._opts.keyword_context_mode is KeywordContextMode.RECEIVER_KEY_V1
            and sig is not None
            and sig.kwarg_name is not None
        ):
            origin = self._receiver_origin(receiver_atom)
            tokens.append(self._token(_Dimension.KEYWORDS, origin, *map(self._text, kw_keys_sig)))
        return ContextId(self._intern.intern_context(tuple(tokens)))

    def _receiver_origin(self, receiver: AtomId | None) -> int:
        site = None if receiver is None else self._intern.get_atom(receiver).alloc_stmt_id
        if site is None:
            return self._intern.intern_context((2,))
        return self._intern.intern_context((2, site))

    def select_heap_context(self, current_ctx: ContextId, alloc_site: StmtId) -> ContextId:
        """Project history for the allocation identified by `(alloc_site, context)`.

        At positive depth a keyword bucket supplements the history suffix.
        Depth zero disables allocation cloning and returns the root context.
        """
        if (depth := self._opts.heap_context_depth) == 0:
            return self.root_context()
        tokens = self._intern.get_context(current_ctx)
        if tokens and self._dimension(tokens[-1]) == _Dimension.KEYWORDS:
            history, keywords = tokens[:-1], tokens[-1:]
            return ContextId(self._intern.intern_context(history[-depth:] + keywords))
        return ContextId(self._intern.intern_context(tokens[-depth:]))
