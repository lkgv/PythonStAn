"""Plan Python argument binding and track caller coverage without executing code."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Generic, TypeVar

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.global_base.builtin_summaries import compute_mutable_escape_closure
from pythonstan.tcb_core.global_base.constraint_builder import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.ir_nodes import ParamSigSpec
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import KeywordContextMode, PointerAnalysisOptions


@dataclass(frozen=True, slots=True)
class BoundArgument:
    """Argument value with the graph slots on which it depends."""

    value: ProductLatticeVal
    producers: tuple[ids.SlotId, ...] = ()

    @property
    def is_open(self) -> bool:
        """Treat bottom and heuristic-only alternatives as incomplete evidence."""
        return not self.value.v_exact or not self.value.is_closed_exact()


@dataclass(frozen=True, slots=True)
class StarredArgument:
    """A completely proved tuple expansion, or an unknown expansion."""

    elements: tuple[BoundArgument, ...] | None = None


@dataclass(frozen=True, slots=True)
class KeywordExpansion:
    """A proved mapping expansion. A None key represents a proven non-string key."""

    items: tuple[tuple[str | None, BoundArgument], ...] | None = None


@dataclass(frozen=True, slots=True)
class CallArguments:
    """Evaluated positional and keyword operands in Python's binding order."""

    positional: tuple[BoundArgument | StarredArgument, ...] = ()
    keywords: tuple[tuple[str, BoundArgument] | KeywordExpansion, ...] = ()
    shape_producers: tuple[ids.SlotId, ...] = ()


@dataclass(frozen=True, slots=True)
class BindingPlan:
    """Normal binding with exact aggregate shapes and conservative element values."""

    named: tuple[tuple[str, BoundArgument], ...]
    varargs: tuple[str, tuple[BoundArgument, ...]] | None
    kwargs: tuple[str, tuple[tuple[str, BoundArgument], ...]] | None
    shape_producers: tuple[ids.SlotId, ...] = ()
    keyword_context_keys: tuple[str, ...] = ()

    @property
    def has_open_args(self) -> bool:
        """Report incomplete value evidence independently of normal binding shape."""
        values = tuple(value for _, value in self.named)
        if self.varargs is not None:
            values += self.varargs[1]
        if self.kwargs is not None:
            values += tuple(value for _, value in self.kwargs[1])
        return any(value.is_open for value in values)


class BindingErrorKind(Enum):
    """A definite argument-binding failure on this alternative."""

    TOO_MANY_POSITIONAL = "too_many_positional"
    POSITIONAL_ONLY_KEYWORD = "positional_only_keyword"
    DUPLICATE_ARGUMENT = "duplicate_argument"
    UNEXPECTED_KEYWORD = "unexpected_keyword"
    NON_STRING_KEYWORD = "non_string_keyword"
    MISSING_ARGUMENT = "missing_argument"


@dataclass(frozen=True, slots=True)
class CallBindingError:
    """Definite TypeError before normal parameter writes."""

    kind: BindingErrorKind
    parameter: str | None = None


@dataclass(frozen=True, slots=True)
class OpenCallBinding:
    """Unresolved input shape or definition-time evidence."""

    reason: str
    parameter: str | None = None


_BindingFailure = CallBindingError | OpenCallBinding
_NamedArguments = tuple[tuple[str, BoundArgument], ...]


def _positional(
    arguments: CallArguments, receiver: BoundArgument | None
) -> tuple[BoundArgument, ...] | OpenCallBinding:
    values = [] if receiver is None else [receiver]
    for item in arguments.positional:
        if isinstance(item, BoundArgument):
            values.append(item)
        elif item.elements is None:
            return OpenCallBinding("unproved_starred_tuple")
        else:
            values.extend(item.elements)
    return tuple(values)


def _keywords(arguments: CallArguments) -> _NamedArguments | _BindingFailure:
    values: dict[str, BoundArgument] = {}
    for item in arguments.keywords:
        entries = item.items if isinstance(item, KeywordExpansion) else (item,)
        if entries is None:
            return OpenCallBinding("unproved_keyword_mapping")
        for name, value in entries:
            if not isinstance(name, str):
                return CallBindingError(BindingErrorKind.NON_STRING_KEYWORD)
            if name in values:
                return CallBindingError(BindingErrorKind.DUPLICATE_ARGUMENT, name)
            values[name] = value
    return tuple(values.items())


def _apply_keywords(
    sig: ParamSigSpec, assigned: dict[str, BoundArgument], keywords: _NamedArguments
) -> _NamedArguments | CallBindingError:
    accepted = set((*sig.pos_or_kw_params, *sig.kwonly_params))
    extras = []
    for name, value in keywords:
        if name in accepted:
            if name in assigned:
                return CallBindingError(BindingErrorKind.DUPLICATE_ARGUMENT, name)
            assigned[name] = value
        elif sig.kwarg_name is not None:
            extras.append((name, value))
        elif name in sig.posonly_params:
            return CallBindingError(BindingErrorKind.POSITIONAL_ONLY_KEYWORD, name)
        else:
            return CallBindingError(BindingErrorKind.UNEXPECTED_KEYWORD, name)
    return tuple(extras)


def _assign_positionals(
    sig: ParamSigSpec, values: tuple[BoundArgument, ...]
) -> (
    tuple[dict[str, BoundArgument], tuple[str, tuple[BoundArgument, ...]] | None] | CallBindingError
):
    names = (*sig.posonly_params, *sig.pos_or_kw_params)
    tail = values[len(names) :]
    if tail and sig.vararg_name is None:
        return CallBindingError(BindingErrorKind.TOO_MANY_POSITIONAL)
    varargs = None if sig.vararg_name is None else (sig.vararg_name, tail)
    return dict(zip(names, values, strict=False)), varargs


def _apply_defaults(
    sig: ParamSigSpec, assigned: dict[str, BoundArgument], defaults: Mapping[str, BoundArgument]
) -> _NamedArguments | _BindingFailure:
    initializer = dict(sig.default_init_vars)
    params = (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
    for name in params:
        if name in assigned:
            continue
        source = initializer.get(name)
        if source is None:
            return CallBindingError(BindingErrorKind.MISSING_ARGUMENT, name)
        actual = defaults.get(source)
        if actual is None:
            return OpenCallBinding("missing_definition_time_default", name)
        assigned[name] = actual
    return tuple((name, assigned[name]) for name in params)


Proof = TypeVar("Proof", covariant=True)


@dataclass(frozen=True, slots=True)
class ExpansionProof(Generic[Proof]):
    """Proved owner contents and slots on which their shape depends."""

    contents: Proof
    producers: tuple[ids.SlotId, ...] = ()


_TupleProofs = Mapping[ids.AtomId, ExpansionProof[tuple[BoundArgument, ...]]]
_MappingProofs = Mapping[ids.AtomId, ExpansionProof[tuple[tuple[str | None, BoundArgument], ...]]]


def _proven_expansion(
    value: BoundArgument, proofs: Mapping[ids.AtomId, ExpansionProof[Proof]] | None
) -> tuple[Proof | None, tuple[ids.SlotId, ...]]:
    if proofs is None or value.is_open or len(value.value.v_exact) != 1:
        return None, ()
    proof = proofs.get(ids.AtomId(next(iter(value.value.v_exact))))
    return (None, ()) if proof is None else (proof.contents, proof.producers)


@dataclass(frozen=True, slots=True)
class PartialBinding:
    """Trusted immutable payload of a resolved functools.partial object."""

    target: ids.AtomId
    positional: tuple[BoundArgument, ...] = ()
    keywords: _NamedArguments = ()


@dataclass(frozen=True, slots=True)
class CallableTarget:
    """Executable callee and effective operands. Wraps metadata records provenance."""

    target: ids.AtomId
    arguments: CallArguments
    receiver: BoundArgument | None = None
    wrapped_metadata: ids.AtomId | None = None


@dataclass(frozen=True, slots=True)
class MethodBinding:
    """Proved method body and descriptor-selected receiver, including a static call."""

    function: ids.AtomId
    receiver: ids.AtomId | None


class CallBindProcessor:
    """Compute normal argument writes only from trusted input shape."""

    def __init__(self, opts: PointerAnalysisOptions | None = None) -> None:
        self._opts: PointerAnalysisOptions = opts if opts is not None else PointerAnalysisOptions()

    def bind_call_arguments(
        self,
        sig: ParamSigSpec,
        arguments: CallArguments,
        defaults: Mapping[str, BoundArgument],
        *,
        bound_self: BoundArgument | None = None,
    ) -> BindingPlan | _BindingFailure:
        """Bind evaluated terms and resolve omitted defaults by defining-scope temporary."""
        positional = _positional(arguments, bound_self)
        if isinstance(positional, OpenCallBinding):
            return positional
        keywords = _keywords(arguments)
        if isinstance(keywords, _BindingFailure):
            return keywords
        assigned_positional = _assign_positionals(sig, positional)
        if isinstance(assigned_positional, CallBindingError):
            return assigned_positional
        assigned, varargs = assigned_positional
        extra = _apply_keywords(sig, assigned, keywords)
        if isinstance(extra, CallBindingError):
            return extra
        bound = _apply_defaults(sig, assigned, defaults)
        if isinstance(bound, _BindingFailure):
            return bound
        kwargs = None if sig.kwarg_name is None else (sig.kwarg_name, extra)
        keys = self._keyword_context_keys(sig, keywords)
        return BindingPlan(bound, varargs, kwargs, arguments.shape_producers, keys)

    def _keyword_context_keys(
        self, sig: ParamSigSpec, keywords: _NamedArguments
    ) -> tuple[str, ...]:
        if (
            sig.kwarg_name is not None
            and self._opts.keyword_context_mode is KeywordContextMode.RECEIVER_KEY_V1
        ):
            return tuple(name for name, _ in keywords)
        return ()

    def bind_constraint_call(
        self,
        call: InclusionConstraint,
        sig: ParamSigSpec,
        read: Callable[[ids.SlotId], ProductLatticeVal],
        defaults: Mapping[str, BoundArgument],
        *,
        bound_self: BoundArgument | None = None,
        tuples: _TupleProofs | None = None,
        mappings: _MappingProofs | None = None,
    ) -> BindingPlan | _BindingFailure:
        """Adapt a solved call constraint using caller-supplied complete unpacking proofs."""
        if call.kind is not ConstraintKind.CALL:
            return OpenCallBinding("constraint_is_not_a_call")
        shapes: list[ids.SlotId] = []
        positional: list[BoundArgument | StarredArgument] = []
        for slot, starred in call.pos_arg_slots:
            value = BoundArgument(read(slot), (slot,))
            if starred:
                elements, producers = _proven_expansion(value, tuples)
                shapes.extend((slot, *producers))
                positional.append(StarredArgument(elements))
            else:
                positional.append(value)
        keywords: list[tuple[str, BoundArgument] | KeywordExpansion] = []
        for name, slot in call.kw_arg_slots:
            value = BoundArgument(read(slot), (slot,))
            if name is None:
                entries, producers = _proven_expansion(value, mappings)
                shapes.extend((slot, *producers))
                keywords.append(KeywordExpansion(entries))
            else:
                keywords.append((name, value))
        arguments = CallArguments(tuple(positional), tuple(keywords), tuple(dict.fromkeys(shapes)))
        return self.bind_call_arguments(sig, arguments, defaults, bound_self=bound_self)

    def resolve_callable_target(
        self,
        target: ids.AtomId,
        arguments: CallArguments,
        intern: ids.SessionInternTable,
        *,
        partials: Mapping[ids.AtomId, PartialBinding],
        methods: Mapping[ids.AtomId, MethodBinding],
        wraps: Mapping[ids.AtomId, ids.AtomId],
    ) -> CallableTarget | _BindingFailure:
        """Follow proved partial payloads and typed method targets."""
        visited: set[ids.AtomId] = set()
        while target not in visited:
            visited.add(target)
            if intern.get_atom(target).kind is not ids.AtomKind.PARTIAL_CALLABLE:
                return self._direct_target(target, arguments, intern, methods, wraps)
            partial = partials.get(target)
            if partial is None:
                return OpenCallBinding("missing_partial_payload")
            keywords = _keywords(arguments)
            if isinstance(keywords, _BindingFailure):
                return keywords
            merged = dict(partial.keywords)
            merged.update(keywords)
            arguments = CallArguments(
                (*partial.positional, *arguments.positional),
                tuple(merged.items()),
                arguments.shape_producers,
            )
            target = partial.target
        return OpenCallBinding("cyclic_partial_payload")

    def _direct_target(
        self,
        target: ids.AtomId,
        arguments: CallArguments,
        intern: ids.SessionInternTable,
        methods: Mapping[ids.AtomId, MethodBinding],
        wraps: Mapping[ids.AtomId, ids.AtomId],
    ) -> CallableTarget | OpenCallBinding:
        desc = intern.get_atom(target)
        if desc.kind in {ids.AtomKind.FUNCTION, ids.AtomKind.BUILTIN_FUNC, ids.AtomKind.CLASS}:
            return CallableTarget(target, arguments, wrapped_metadata=wraps.get(target))
        method = (
            methods.get(target)
            if desc.kind in {ids.AtomKind.BOUND_METHOD, ids.AtomKind.INSTANCE}
            else None
        )
        if method is None:
            return OpenCallBinding("unresolved_callable_target")
        if desc.kind is ids.AtomKind.BOUND_METHOD and (
            method.receiver is None or method.receiver != desc.receiver_atom
        ):
            return OpenCallBinding("unproved_bound_receiver")
        if intern.get_atom(method.function).kind not in {
            ids.AtomKind.FUNCTION,
            ids.AtomKind.BUILTIN_FUNC,
        }:
            return OpenCallBinding("unproved_method_body")
        receiver = (
            None
            if method.receiver is None
            else BoundArgument(ProductLatticeVal.from_exact_atom(method.receiver))
        )
        return CallableTarget(method.function, arguments, receiver, wraps.get(method.function))


@dataclass(frozen=True, slots=True)
class CallerEvidence:
    """Inform callers about argument and callee closure independently."""

    has_open_args: bool
    callee_closed_exact: bool


class ScopeCallerClosureTable:
    """Accumulate per-target call and escape evidence within one solve epoch."""

    def __init__(self) -> None:
        self._callers: dict[ScopeId, dict[tuple[ScopeId, StmtId], CallerEvidence]] = {}
        self._escaped: set[ScopeId] = set()

    def record_resolved_call_edge(
        self,
        caller_scope: ScopeId,
        site: StmtId,
        callee_scope: ScopeId,
        has_open_args: bool,
        *,
        callee_closed_exact: bool = False,
    ) -> bool:
        """Record monotonic observations of this candidate call edge."""
        sites = self._callers.setdefault(callee_scope, {})
        key = caller_scope, site
        previous = sites.get(key, CallerEvidence(False, True))
        observed = CallerEvidence(
            previous.has_open_args or has_open_args,
            previous.callee_closed_exact and callee_closed_exact,
        )
        if key in sites and observed == previous:
            return False
        sites[key] = observed
        return True

    def mark_scope_escaped_or_open_callee(self, callee_scope: ScopeId) -> bool:
        """Record a possible external invocation, including a synthetic entry."""
        if callee_scope in self._escaped:
            return False
        self._escaped.add(callee_scope)
        return True

    def mark_external_escape(
        self,
        roots: Iterable[ids.AtomId],
        heap_neighbors: Callable[[ids.AtomId], Iterable[ids.AtomId]],
        intern: ids.SessionInternTable,
        callable_scope: Callable[[ids.AtomId], ScopeId | None],
    ) -> tuple[ScopeId, ...]:
        """Follow reachable heap values and mark exposed callable scopes."""
        escaped = compute_mutable_escape_closure(roots, heap_neighbors, intern)
        scopes = {scope for atom in escaped if (scope := callable_scope(atom)) is not None}
        return tuple(
            scope for scope in sorted(scopes) if self.mark_scope_escaped_or_open_callee(scope)
        )

    def is_scope_callers_closed(self, scope_id: ScopeId) -> bool:
        """Require at least one known edge and exact, unescaped caller evidence."""
        sites = self._callers.get(scope_id, {})
        return (
            bool(sites)
            and scope_id not in self._escaped
            and all(evidence.callee_closed_exact for evidence in sites.values())
        )
