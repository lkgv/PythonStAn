"""Global heap partitions and transfers for lazy Python protocols."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from enum import Enum, StrEnum
from functools import partial

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_ops as ops
from pythonstan.tcb_core.ir_nodes import IRFuncDef
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Value,
)
from pythonstan.tcb_core.options import ContainerSensitivityMode, PointerAnalysisOptions


class SuspensionKind(Enum):
    """Distinguish suspended bodies from wrappers that drive those bodies."""

    GENERATOR = (ids.AtomKind.GENERATOR, "builtins.generator")
    ASYNC_GENERATOR = (ids.AtomKind.GENERATOR, "builtins.async_generator")
    COROUTINE = (ids.AtomKind.COROUTINE, "builtins.coroutine")
    CONTEXT_MANAGER = (ids.AtomKind.INSTANCE, "contextlib._GeneratorContextManager")
    ASYNC_CONTEXT_MANAGER = (ids.AtomKind.INSTANCE, "contextlib._AsyncGeneratorContextManager")


class SuspensionChannel(StrEnum):
    """Field labels shared with the producer of suspension summaries."""

    YIELD = "$yield"
    RETURN = "$return"
    RAISE = "$raise"
    SEND = "$send"


class SuspensionPhase(Enum):
    """Trusted state at the protocol site for a single-use lazy object."""

    FRESH = "fresh"
    ENTERED = "entered"


def suspension_kind(definition: IRFuncDef) -> SuspensionKind | None:
    """Classify a definition from IR flags without examining its name."""
    if definition.is_generator:
        return SuspensionKind.ASYNC_GENERATOR if definition.is_async else SuspensionKind.GENERATOR
    return SuspensionKind.COROUTINE if definition.is_async or definition.is_coroutine else None


def suspension_slot(owner: ids.AtomId, channel: SuspensionChannel) -> ids.SlotDescriptor:
    """Describe a heap slot for one suspended-body channel."""
    return ids.make_field_slot_desc(owner, channel.value)


@dataclass(frozen=True, slots=True)
class SuspensionSummary:
    """Trusted body bounds and wrapper linkage supplied by the solver."""

    kind: SuspensionKind
    yielded: Value
    returned: Value
    raised: Value
    may_return_before_yield: bool = True
    may_yield_after_resume: bool = True
    may_suppress_exception: bool = True
    may_propagate_exception: bool = True
    wrapped_generator: ids.AtomId | None = None
    phase: SuspensionPhase | None = None


@dataclass(frozen=True, slots=True)
class ProtocolTransfer:
    """Keep expression results, outward yields, exceptions and resume input distinct."""

    normal: Value = field(default_factory=Value.bottom)
    yielded: Value = field(default_factory=Value.bottom)
    raised: Value = field(default_factory=Value.bottom)
    sent: Value = field(default_factory=Value.bottom)
    may_complete: bool = False

    def join(self, peer: ProtocolTransfer, norm: ConstantQuotientNormalizer) -> ProtocolTransfer:
        """Merge independent receiver alternatives."""
        return ProtocolTransfer(
            self.normal.join(peer.normal, norm),
            self.yielded.join(peer.yielded, norm),
            self.raised.join(peer.raised, norm),
            self.sent.join(peer.sent, norm),
            self.may_complete or peer.may_complete,
        )


@dataclass(frozen=True, slots=True)
class CallbackFlow:
    """Describe a callback activated when the iterator consumes an element."""

    target: Value
    args: tuple[Value, ...]


@dataclass(frozen=True, slots=True)
class ContainerTransfer:
    """An expression or iteration value with possible protocol and heap effects."""

    normal: Value
    raised: Value = field(default_factory=Value.bottom)
    writes: tuple[tuple[ids.SlotDescriptor, Value], ...] = ()
    may_remove: ids.SlotDescriptor | None = None
    callback: CallbackFlow | None = None


@dataclass(frozen=True, slots=True)
class DictEntry:
    """Contain the solver's upper bound for one proved dictionary partition."""

    slot: ids.SlotDescriptor
    value: Value
    may_be_absent: bool = True


_BOTTOM = Value.bottom()
_NONE = Value.from_exact_atom(ids.NONE_ATOM_ID)
_IterationStmt = ops.IRYieldFromStmt | ops.IRUnaryOp
_SummaryMap = Mapping[ids.AtomId, SuspensionSummary]


class ContainerAndIterProcessor:
    """Calculate transfers from trusted session metadata without executing code."""

    def __init__(
        self,
        opts: PointerAnalysisOptions,
        intern: ids.SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> None:
        self._opts = opts
        self._intern = intern
        self._norm = norm

    def _atom(self, desc: AtomDescriptor) -> Value:
        return Value.from_exact_atom(self._intern.intern_atom(desc))

    def _open(self, site: StmtId, inherited: Value = _BOTTOM) -> Value:
        port = self._intern.intern_port(ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site))
        return Value(omega_open=inherited.omega_open.add(port))

    def _exception(self, name: str) -> Value:
        qualname = f"builtins.{name}"
        return self._atom(AtomDescriptor(ids.AtomKind.INSTANCE, qualname, class_qualname=qualname))

    def make_call_result(self, site: StmtId, qualname: str, kind: SuspensionKind) -> Value:
        """Return a lazy object from a known suspension-producing call site."""
        atom_kind, runtime_type = kind.value
        return self._atom(AtomDescriptor(atom_kind, qualname, site, runtime_type))

    def _summary(self, owner: ids.AtomId, summaries: _SummaryMap) -> SuspensionSummary | None:
        summary = summaries.get(owner)
        if summary is None:
            return None
        desc = self._intern.get_atom(owner)
        return summary if (desc.kind, desc.class_qualname) == summary.kind.value else None

    def _project(
        self,
        source: Value,
        summaries: _SummaryMap,
        known: Callable[[ids.AtomId, SuspensionSummary], ProtocolTransfer | None],
        unknown: ProtocolTransfer,
    ) -> ProtocolTransfer:
        result = ProtocolTransfer()
        for item in source.v_exact:
            owner = ids.AtomId(item)
            summary = self._summary(owner, summaries)
            resolved = known(owner, summary) if summary is not None else None
            result = result.join(resolved or unknown, self._norm)
        if not source.v_exact or not source.is_closed_exact():
            result = result.join(unknown, self._norm)
        return result

    def handle_iter_and_generator(
        self, stmt: _IterationStmt, source: Value, summaries: _SummaryMap, *, sent: Value = _NONE
    ) -> ProtocolTransfer:
        """Project a known generator/coroutine or retain an opaque alternative."""
        delegating = isinstance(stmt, ops.IRYieldFromStmt) and not stmt.is_await
        opened = self._open(stmt.stmt_id, source)
        unknown = ProtocolTransfer(
            opened, opened if delegating else _BOTTOM, opened, sent if delegating else _BOTTOM, True
        )
        return self._project(source, summaries, partial(self._resume, stmt, sent), unknown)

    def _resume(
        self, stmt: _IterationStmt, sent: Value, owner: ids.AtomId, summary: SuspensionSummary
    ) -> ProtocolTransfer | None:
        match stmt:
            case ops.IRYieldFromStmt(is_await=True) | ops.IRUnaryOp(op=ops.UnaryOpKind.AWAIT):
                if summary.kind is SuspensionKind.COROUTINE:
                    return self._await_result(summary)
            case ops.IRYieldFromStmt():
                if summary.kind is SuspensionKind.GENERATOR:
                    returned = summary.returned
                    return ProtocolTransfer(
                        returned, summary.yielded, summary.raised, sent, returned != _BOTTOM
                    )
            case ops.IRUnaryOp(op=ops.UnaryOpKind.ITER_INIT | ops.UnaryOpKind.ITER_NEXT):
                if summary.kind is SuspensionKind.GENERATOR:
                    if stmt.op is ops.UnaryOpKind.ITER_NEXT:
                        return self._next(summary)
                    return ProtocolTransfer(Value.from_exact_atom(owner), may_complete=True)
        return None

    def _next(self, summary: SuspensionSummary) -> ProtocolTransfer:
        completes = summary.returned != _BOTTOM
        raised = summary.raised
        if completes:
            raised = raised.join(self._exception("StopIteration"), self._norm)
        return ProtocolTransfer(summary.yielded, raised=raised, sent=_NONE, may_complete=completes)

    def _await_result(self, summary: SuspensionSummary) -> ProtocolTransfer:
        raised = summary.raised
        if summary.phase is not SuspensionPhase.FRESH:
            raised = raised.join(self._exception("RuntimeError"), self._norm)
        returned = summary.returned
        return ProtocolTransfer(returned, raised=raised, may_complete=returned != _BOTTOM)

    def handle_with_protocol(
        self,
        stmt: ops.IRWithEnter | ops.IRWithExit,
        source: Value,
        summaries: _SummaryMap,
        *,
        exception: Value = _BOTTOM,
    ) -> ProtocolTransfer:
        """Drive the linked generator of a trusted context-manager wrapper."""
        opened = self._open(stmt.stmt_id, source)
        unknown = ProtocolTransfer(
            opened, raised=opened.join(exception, self._norm), may_complete=True
        )
        resolve = partial(self._with, stmt, summaries, exception)
        return self._project(source, summaries, resolve, unknown)

    def _with(
        self,
        stmt: ops.IRWithEnter | ops.IRWithExit,
        summaries: _SummaryMap,
        exception: Value,
        _owner: ids.AtomId,
        wrapper: SuspensionSummary,
    ) -> ProtocolTransfer | None:
        kind, body_kind = (
            (SuspensionKind.ASYNC_CONTEXT_MANAGER, SuspensionKind.ASYNC_GENERATOR)
            if stmt.is_async
            else (SuspensionKind.CONTEXT_MANAGER, SuspensionKind.GENERATOR)
        )
        exiting = isinstance(stmt, ops.IRWithExit)
        phase = SuspensionPhase.ENTERED if exiting else SuspensionPhase.FRESH
        if (
            wrapper.kind is not kind
            or wrapper.wrapped_generator is None
            or wrapper.phase is not phase
        ):
            return None
        body = self._summary(wrapper.wrapped_generator, summaries)
        if body is None or body.kind is not body_kind:
            return None
        if isinstance(stmt, ops.IRWithExit):
            return self._exit(stmt, body, exception)
        raised = body.raised
        if body.may_return_before_yield:
            raised = raised.join(self._exception("RuntimeError"), self._norm)
        return ProtocolTransfer(body.yielded, raised=raised, may_complete=body.yielded != _BOTTOM)

    def _exit(self, stmt: ops.IRWithExit, body: SuspensionSummary, exc: Value) -> ProtocolTransfer:
        raised = body.raised
        clean = stmt.exc_var is None
        if body.may_yield_after_resume:
            raised = raised.join(self._exception("RuntimeError"), self._norm)
        if not clean and body.may_propagate_exception:
            pending = self._open(stmt.stmt_id) if exc == _BOTTOM else exc
            raised = raised.join(pending, self._norm)
        completes = body.returned != _BOTTOM and (clean or body.may_suppress_exception)
        # A successful exit supplies no as-target value. None marks its normal successor.
        return ProtocolTransfer(
            _NONE if completes else _BOTTOM, raised=raised, may_complete=completes
        )

    def tuple_partition(
        self, owner: ids.AtomId, index: int, length: int
    ) -> ids.SlotDescriptor | None:
        """Describe an indexed element, wildcard budget fold, or known bounds failure."""
        if not -length <= index < length:
            return None
        coarse = self._opts.container_sensitivity is ContainerSensitivityMode.COARSE_ELEM
        if coarse or length > self._opts.max_tuple_exact_slots:
            return ids.make_field_slot_desc(owner, None)
        return ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, owner, f"tuple#{index % length}")

    def dict_partition(
        self,
        owner: ids.AtomId,
        key: Value,
        occupied: Collection[ids.SlotDescriptor],
        *,
        trusted_identity: bool = False,
    ) -> ids.SlotDescriptor:
        """Partition one proved built-in dictionary key, respecting the exact-key budget."""
        fallback = ids.make_field_slot_desc(owner, None)
        if self._opts.container_sensitivity is ContainerSensitivityMode.COARSE_ELEM:
            return fallback
        if len(key.v_exact) != 1 or not key.is_closed_exact():
            return fallback
        atom = ids.AtomId(next(iter(key.v_exact)))
        slot = self._key_slot(owner, atom, trusted_identity)
        if slot is None or (
            slot not in occupied and len(occupied) >= self._opts.max_dict_exact_keys
        ):
            return fallback
        return slot

    def _key_slot(
        self, owner: ids.AtomId, key: ids.AtomId, trusted_identity: bool
    ) -> ids.SlotDescriptor | None:
        desc = self._intern.get_atom(key)
        kind, value = desc.kind, desc.const_val
        if kind in {ids.AtomKind.CONST_BOOL, ids.AtomKind.CONST_INT} and isinstance(value, int):
            return ids.make_field_slot_desc(owner, str(int(value)))
        concrete_type = {
            ids.AtomKind.CONST_STR: str,
            ids.AtomKind.CONST_BYTES: bytes,
            ids.AtomKind.CONST_NONE: type(None),
        }.get(kind)
        if concrete_type is not None and type(value) is concrete_type:
            return ids.make_field_slot_desc(owner, repr(value))
        if (
            self._opts.container_sensitivity is ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY
            and self._opts.enable_dict_identity_keys
            and trusted_identity
            and kind in {ids.AtomKind.CLASS, ids.AtomKind.FUNCTION}
        ):
            return ids.SlotDescriptor(ids.SlotKind.DICT_IDENTITY_KEY, owner, str(key))
        return None

    def handle_container_method(
        self,
        site: StmtId,
        owner: ids.AtomId,
        name: str,
        args: tuple[Value, ...],
        *,
        entry: DictEntry | None = None,
    ) -> ContainerTransfer:
        """Model supported exact built-in methods, leaving other calls open."""
        desc = self._intern.get_atom(owner)
        owner_type = desc.class_qualname if desc.kind is ids.AtomKind.INSTANCE else None
        match owner_type, name, args:
            case "builtins.list", "append", (item,):
                return ContainerTransfer(
                    _NONE, writes=((ids.make_field_slot_desc(owner, None), item),)
                )
            case "builtins.dict", ("keys" | "values" | "items"), ():
                kind = f"builtins.dict_{name}"
                view = AtomDescriptor(ids.AtomKind.DICT_VIEW, kind, site, kind, receiver_atom=owner)
                return ContainerTransfer(self._atom(view))
            case "builtins.dict", ("get" | "setdefault" | "pop"), (key, *rest):
                if len(rest) <= 1 and entry is not None:
                    identity = entry.slot.kind is ids.SlotKind.DICT_IDENTITY_KEY
                    slot = self.dict_partition(owner, key, (), trusted_identity=identity)
                    if slot == entry.slot and slot.kind is not ids.SlotKind.FIELD_ANY:
                        return self._dict_entry_transfer(name, args, entry)
        opened = self._open(site)
        return ContainerTransfer(opened, opened)

    def _dict_entry_transfer(
        self, name: str, args: tuple[Value, ...], entry: DictEntry
    ) -> ContainerTransfer:
        present = entry.value
        removed = entry.slot if name == "pop" and present != _BOTTOM else None
        if not entry.may_be_absent:
            return ContainerTransfer(present, may_remove=removed)
        if name == "pop" and len(args) == 1:
            return ContainerTransfer(present, self._exception("KeyError"), may_remove=removed)
        default = args[1] if len(args) == 2 else _NONE
        writes = ((entry.slot, default),) if name == "setdefault" else ()
        result = present.join(default, self._norm)
        return ContainerTransfer(result, writes=writes, may_remove=removed)

    def project_builtin_iteration(
        self,
        site: StmtId,
        builtin: str,
        elements: tuple[Value, ...],
        *,
        raised: Value = _BOTTOM,
        callback: Value | None = None,
        callback_result: Value | None = None,
        row_key: str = "",
    ) -> ContainerTransfer:
        """Transfer one iteration of a resolved built-in consumer from input element bounds."""
        if builtin in {"iter", "reversed", "next"} and len(elements) == 1:
            return ContainerTransfer(elements[0], raised)
        if builtin == "zip" or (builtin == "enumerate" and len(elements) == 1):
            if builtin == "enumerate":
                elements = (Value.from_exact_atom(ids.INT_TOP_ID), *elements)
            return self._iteration_tuple(site, elements, raised, row_key)
        if builtin in {"map", "filter"} and elements:
            return self._callback_iteration(
                site, builtin, elements, raised, callback, callback_result
            )
        opened = self._open(site)
        return ContainerTransfer(opened, raised.join(opened, self._norm))

    def _iteration_tuple(
        self, site: StmtId, elements: tuple[Value, ...], raised: Value, row_key: str
    ) -> ContainerTransfer:
        if not elements or _BOTTOM in elements:
            return ContainerTransfer(_BOTTOM, raised)
        label = f"$tuple:{len(elements)}" + (f":{row_key}" if row_key else "")
        owner = self._intern.intern_atom(
            AtomDescriptor(ids.AtomKind.INSTANCE, label, site, "builtins.tuple")
        )
        writes = []
        for i, element in enumerate(elements):
            slot = self.tuple_partition(owner, i, len(elements))
            assert slot is not None
            writes.append((slot, element))
        return ContainerTransfer(Value.from_exact_atom(owner), raised, tuple(writes))

    def _callback_iteration(
        self,
        site: StmtId,
        builtin: str,
        elements: tuple[Value, ...],
        raised: Value,
        callback: Value | None,
        callback_result: Value | None,
    ) -> ContainerTransfer:
        if _BOTTOM in elements:
            return ContainerTransfer(_BOTTOM, raised)
        opened = self._open(site)
        raised = raised.join(opened, self._norm)
        if builtin == "filter" and len(elements) == 1:
            effect = CallbackFlow(callback, elements) if callback is not None else None
            return ContainerTransfer(elements[0], raised, callback=effect)
        if builtin == "map" and callback is not None:
            element = opened if callback_result is None else callback_result
            return ContainerTransfer(element, raised, callback=CallbackFlow(callback, elements))
        return ContainerTransfer(opened, raised)
