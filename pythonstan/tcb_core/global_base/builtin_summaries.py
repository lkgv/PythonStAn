"""Declarative transfer rules for builtins and unknown external calls."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
from types import MappingProxyType
from typing import Final, TypeVar

from pythonstan.tcb_core.lattice.intern_table import (
    AtomId,
    AtomKind,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.options import PointerAnalysisOptions, StdlibSummaryTier


class BuiltinTransferKind(Enum):
    """Abstract transfer performed by a declared builtin."""

    PURE_SCALAR = "pure_scalar"
    TYPE_PREDICATE = "type_predicate"
    CONTAINER_READ = "container_read"
    CONTAINER_WRITE = "container_write"
    ATTR_REFLECT_READ = "attr_reflect_read"
    ATTR_REFLECT_WRITE = "attr_reflect_write"
    ITER_CREATE = "iter_create"
    ITER_NEXT = "iter_next"
    ENV_CONFIG_READ = "env_config_read"
    REFLECTIVE_IMPORT = "reflective_import"
    CONTEXTMANAGER = "contextmanager"
    ASYNC_CONTEXTMANAGER = "asynccontextmanager"
    WRAPS = "wraps"
    PARTIAL = "partial"
    LRU_CACHE = "lru_cache"
    PROPERTY = "property"
    CACHED_PROPERTY = "cached_property"
    ATTRGETTER = "attrgetter"
    ITEMGETTER = "itemgetter"
    METHODCALLER = "methodcaller"
    SHALLOW_COPY = "shallow_copy"
    DEEP_COPY = "deep_copy"
    DESERIALIZE = "deserialize"
    ITER_COMPOSE = "iter_compose"
    CONSTRUCT = "construct"
    DATACLASS = "dataclass"
    BIND_METHOD = "bind_method"
    CALLBACK_DISPATCH = "callback_dispatch"
    UNMODELED_NATIVE_EXT = "unmodeled_native_ext"


Argument = TypeVar("Argument")


@dataclass(frozen=True, slots=True)
class PositionalCall:
    """Positional binding and protocol dispatch for a declared overload."""

    required: tuple[str, ...]
    optional: tuple[str, ...] = ()
    protocols: tuple[str, ...] = ()
    default_on_exception: str | None = None

    def accepts(self, count: int) -> bool:
        """Check the arity of a fully expanded positional call."""
        return len(self.required) <= count <= len(self.required) + len(self.optional)

    def bind(self, args: Sequence[Argument]) -> tuple[tuple[str, Argument], ...] | None:
        """Bind evaluated operands without inserting an absent optional argument."""
        if not self.accepts(len(args)):
            return None
        parameters = (*self.required, *self.optional)
        return tuple(zip(parameters[: len(args)], args, strict=True))


@dataclass(frozen=True, slots=True)
class BuiltinSummaryRule:
    """Transfer metadata interpreted by the analysis without calling Python."""

    qualname: str
    kind: BuiltinTransferKind
    return_atom_kind: AtomKind | None = None
    emits_open_port: OpenPortKind | None = None
    propagates_default_arg_idx: int | None = None
    mutates_reachable_args: bool = False
    positional: tuple[PositionalCall, ...] = ()
    wrapped_target_arg: int | None = None

    def positional_overload(self, count: int) -> PositionalCall | None:
        """Select an overload after the caller proves positional argument shape."""
        return next((overload for overload in self.positional if overload.accepts(count)), None)


_SCALAR_RETURNS: Final[tuple[tuple[str, AtomKind], ...]] = (
    ("builtins.len", AtomKind.CONST_INT),
    ("builtins.int", AtomKind.CONST_INT),
    ("builtins.str", AtomKind.CONST_STR),
    ("builtins.float", AtomKind.CONST_FLOAT),
    ("builtins.bool", AtomKind.CONST_BOOL),
    ("builtins.bytes", AtomKind.CONST_BYTES),
    ("builtins.type", AtomKind.CLASS),
    ("builtins.super", AtomKind.INSTANCE),
)
_VOID_WRITES: Final[tuple[str, ...]] = (
    "list.append",
    "list.extend",
    "dict.update",
    "set.add",
    "set.update",
)
_BUILTIN_RECEIVERS = frozenset({"dict", "list", "set"})
_DESERIALIZERS = frozenset({"json.loads", "pickle.loads"})
_IMMUTABLE_KINDS: Final[frozenset[AtomKind]] = frozenset(
    {
        AtomKind.CONST_INT,
        AtomKind.CONST_STR,
        AtomKind.CONST_FLOAT,
        AtomKind.CONST_BOOL,
        AtomKind.CONST_NONE,
        AtomKind.CONST_BYTES,
        AtomKind.STR_TOP,
        AtomKind.INT_TOP,
        AtomKind.FUNCTION,
        AtomKind.BUILTIN_FUNC,
    }
)


def _reflect_protocol_rules() -> tuple[BuiltinSummaryRule, ...]:
    transfer = BuiltinTransferKind
    return (
        BuiltinSummaryRule(
            "builtins.getattr",
            transfer.ATTR_REFLECT_READ,
            propagates_default_arg_idx=2,
            positional=(
                PositionalCall(("object", "name"), ("default",), ("__getattribute__", "__getattr__"), "builtins.AttributeError"),
            ),
        ),
        BuiltinSummaryRule(
            "builtins.setattr",
            transfer.ATTR_REFLECT_WRITE,
            AtomKind.CONST_NONE,
            positional=(PositionalCall(("object", "name", "value"), protocols=("__setattr__",)),),
        ),
        BuiltinSummaryRule("builtins.object.__getattribute__", transfer.ATTR_REFLECT_READ, positional=(PositionalCall(("self", "name")),)),
        BuiltinSummaryRule("builtins.object.__setattr__", transfer.ATTR_REFLECT_WRITE, AtomKind.CONST_NONE, positional=(PositionalCall(("self", "name", "value")),)),
        BuiltinSummaryRule("builtins.vars", transfer.ATTR_REFLECT_READ, AtomKind.INSTANCE, positional=(PositionalCall((), ("object",)),)),
    )


def _protocol_rules() -> tuple[BuiltinSummaryRule, ...]:
    transfer = BuiltinTransferKind
    return (
        *_reflect_protocol_rules(),
        BuiltinSummaryRule(
            "builtins.anext",
            transfer.ITER_NEXT,
            propagates_default_arg_idx=1,
            positional=(PositionalCall(("iterator",), ("default",), ("__anext__",), "builtins.StopAsyncIteration"),),
        ),
        BuiltinSummaryRule(
            "builtins.iter",
            transfer.ITER_CREATE,
            AtomKind.INSTANCE,
            positional=(
                PositionalCall(("iterable",), protocols=("__iter__", "__getitem__")),
                PositionalCall(("callable", "sentinel"), protocols=("__call__", "__eq__")),
            ),
        ),
        BuiltinSummaryRule(
            "builtins.next",
            transfer.ITER_NEXT,
            propagates_default_arg_idx=1,
            positional=(PositionalCall(("iterator",), ("default",), ("__next__",), "builtins.StopIteration"),),
        ),
    )


def _container_builtin_rules() -> tuple[BuiltinSummaryRule, ...]:
    transfer = BuiltinTransferKind
    lookup = OpenPortKind.OPEN_CONTAINER_LOOKUP
    return (
        *(BuiltinSummaryRule(name, transfer.CONTAINER_WRITE, AtomKind.CONST_NONE) for name in _VOID_WRITES),
        BuiltinSummaryRule("list.pop", transfer.CONTAINER_WRITE, emits_open_port=lookup),
        BuiltinSummaryRule("list.index", transfer.CONTAINER_READ, AtomKind.CONST_INT),
        BuiltinSummaryRule("builtins.tuple.index", transfer.CONTAINER_READ, AtomKind.CONST_INT),
        BuiltinSummaryRule("dict.get", transfer.CONTAINER_READ, emits_open_port=lookup, propagates_default_arg_idx=1),
        BuiltinSummaryRule("dict.pop", transfer.CONTAINER_WRITE, emits_open_port=lookup, propagates_default_arg_idx=1),
        BuiltinSummaryRule("dict.setdefault", transfer.CONTAINER_WRITE, emits_open_port=lookup, propagates_default_arg_idx=1),
        BuiltinSummaryRule("dict.keys", transfer.CONTAINER_READ),
        BuiltinSummaryRule("dict.values", transfer.CONTAINER_READ),
        BuiltinSummaryRule("dict.items", transfer.CONTAINER_READ),
    )


def _builtin_rules() -> tuple[BuiltinSummaryRule, ...]:
    transfer = BuiltinTransferKind
    return (
        *_protocol_rules(),
        *(BuiltinSummaryRule(name, transfer.PURE_SCALAR, kind) for name, kind in _SCALAR_RETURNS),
        *(
            BuiltinSummaryRule(f"builtins.{name}", transfer.TYPE_PREDICATE, AtomKind.CONST_BOOL)
            for name in ("isinstance", "issubclass", "callable")
        ),
        *_container_builtin_rules(),
        BuiltinSummaryRule("builtins.hasattr", transfer.TYPE_PREDICATE, AtomKind.CONST_BOOL),
        BuiltinSummaryRule(
            "builtins.property",
            transfer.PROPERTY,
            emits_open_port=OpenPortKind.EXT_OPEN_TOP,
            mutates_reachable_args=True,
            wrapped_target_arg=0,
        ),
        *(BuiltinSummaryRule(f"builtins.{name}", transfer.CONSTRUCT, mutates_reachable_args=True) for name in ("open", "range", "sorted")),
        *(
            BuiltinSummaryRule(f"builtins.{name}", transfer.ITER_COMPOSE, mutates_reachable_args=True)
            for name in ("enumerate", "zip", "map", "filter", "reversed")
        ),
    )


def _async_and_contextvar_rules() -> tuple[BuiltinSummaryRule, ...]:
    kind = BuiltinTransferKind
    return (
        BuiltinSummaryRule("asyncio.run", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("asyncio.to_thread", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("asyncio.create_task", kind.CALLBACK_DISPATCH, AtomKind.INSTANCE, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("asyncio.gather", kind.CALLBACK_DISPATCH, AtomKind.INSTANCE, mutates_reachable_args=True),
        BuiltinSummaryRule("asyncio.get_running_loop", kind.CONSTRUCT, AtomKind.INSTANCE),
        BuiltinSummaryRule("asyncio.get_event_loop", kind.CONSTRUCT, AtomKind.INSTANCE),
        BuiltinSummaryRule("asyncio.AbstractEventLoop.run_in_executor", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=1),
        BuiltinSummaryRule("asyncio.Task.add_done_callback", kind.CALLBACK_DISPATCH, AtomKind.CONST_NONE, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("contextvars.ContextVar", kind.CONSTRUCT, AtomKind.INSTANCE),
        BuiltinSummaryRule("contextvars.ContextVar.get", kind.CONTAINER_READ, propagates_default_arg_idx=0),
        BuiltinSummaryRule("contextvars.ContextVar.set", kind.CONTAINER_WRITE, AtomKind.INSTANCE),
        BuiltinSummaryRule("contextvars.ContextVar.reset", kind.CONTAINER_WRITE, AtomKind.CONST_NONE),
        BuiltinSummaryRule("contextvars.copy_context", kind.CONSTRUCT, AtomKind.INSTANCE),
        BuiltinSummaryRule("contextvars.Context.run", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("contextlib.ExitStack", kind.CONSTRUCT, AtomKind.INSTANCE),
        BuiltinSummaryRule("contextlib.ExitStack.enter_context", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("contextlib.AsyncExitStack", kind.CONSTRUCT, AtomKind.INSTANCE),
        BuiltinSummaryRule("contextlib.AsyncExitStack.enter_async_context", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=0),
    )


def _concurrency_stdlib_rules() -> tuple[BuiltinSummaryRule, ...]:
    kind = BuiltinTransferKind
    thread_pos = (PositionalCall((), ("group", "target", "name", "args", "kwargs")),)
    timer_pos = (PositionalCall(("interval", "function"), ("args", "kwargs")),)
    return (
        BuiltinSummaryRule(
            "threading.Thread", kind.CALLBACK_DISPATCH, AtomKind.INSTANCE, mutates_reachable_args=True, positional=thread_pos, wrapped_target_arg=1
        ),
        BuiltinSummaryRule("threading.Thread.start", kind.CALLBACK_DISPATCH, AtomKind.CONST_NONE, mutates_reachable_args=True),
        BuiltinSummaryRule("threading.Thread.run", kind.CALLBACK_DISPATCH, AtomKind.CONST_NONE, mutates_reachable_args=True),
        BuiltinSummaryRule(
            "threading.Timer", kind.CALLBACK_DISPATCH, AtomKind.INSTANCE, mutates_reachable_args=True, positional=timer_pos, wrapped_target_arg=1
        ),
        BuiltinSummaryRule("concurrent.futures.Executor", kind.CONSTRUCT, AtomKind.INSTANCE, mutates_reachable_args=True),
        BuiltinSummaryRule("concurrent.futures.ThreadPoolExecutor", kind.CONSTRUCT, AtomKind.INSTANCE, mutates_reachable_args=True),
        BuiltinSummaryRule("concurrent.futures.ProcessPoolExecutor", kind.CONSTRUCT, AtomKind.INSTANCE, mutates_reachable_args=True),
        *(
            BuiltinSummaryRule(
                f"concurrent.futures.{cls}.submit", kind.CALLBACK_DISPATCH, AtomKind.INSTANCE, mutates_reachable_args=True, wrapped_target_arg=0
            )
            for cls in ("Executor", "ThreadPoolExecutor", "ProcessPoolExecutor")
        ),
        *_async_and_contextvar_rules(),
    )


def _stdlib_rules() -> tuple[BuiltinSummaryRule, ...]:
    kind = BuiltinTransferKind
    return (
        BuiltinSummaryRule("contextlib.contextmanager", kind.CONTEXTMANAGER, wrapped_target_arg=0),
        BuiltinSummaryRule("contextlib.asynccontextmanager", kind.ASYNC_CONTEXTMANAGER, wrapped_target_arg=0),
        BuiltinSummaryRule("functools.wraps", kind.WRAPS, wrapped_target_arg=0),
        BuiltinSummaryRule("functools.partial", kind.PARTIAL, wrapped_target_arg=0),
        BuiltinSummaryRule("functools.lru_cache", kind.LRU_CACHE),
        BuiltinSummaryRule("functools.cached_property", kind.CACHED_PROPERTY, wrapped_target_arg=0),
        BuiltinSummaryRule("functools.singledispatch", kind.WRAPS, wrapped_target_arg=0),
        BuiltinSummaryRule("functools.reduce", kind.CALLBACK_DISPATCH, mutates_reachable_args=True, wrapped_target_arg=0),
        BuiltinSummaryRule("operator.attrgetter", kind.ATTRGETTER),
        BuiltinSummaryRule("operator.itemgetter", kind.ITEMGETTER),
        BuiltinSummaryRule("operator.methodcaller", kind.METHODCALLER),
        BuiltinSummaryRule("operator.or_", kind.CALLBACK_DISPATCH),
        BuiltinSummaryRule("operator.add", kind.CALLBACK_DISPATCH),
        BuiltinSummaryRule("operator.truediv", kind.CALLBACK_DISPATCH),
        BuiltinSummaryRule("operator.contains", kind.TYPE_PREDICATE, AtomKind.CONST_BOOL),
        BuiltinSummaryRule("copy.copy", kind.SHALLOW_COPY, mutates_reachable_args=True),
        BuiltinSummaryRule("copy.deepcopy", kind.DEEP_COPY, mutates_reachable_args=True),
        BuiltinSummaryRule("dataclasses.dataclass", kind.DATACLASS, mutates_reachable_args=True),
        BuiltinSummaryRule("types.MethodType", kind.BIND_METHOD, wrapped_target_arg=0),
        BuiltinSummaryRule("types.new_class", kind.CALLBACK_DISPATCH, AtomKind.CLASS, mutates_reachable_args=True),
        *(
            BuiltinSummaryRule(f"collections.{name}", kind.CONSTRUCT, mutates_reachable_args=True)
            for name in ("defaultdict", "Counter", "deque", "OrderedDict", "namedtuple")
        ),
        *(
            BuiltinSummaryRule(f"itertools.{name}", kind.ITER_COMPOSE, mutates_reachable_args=True)
            for name in ("chain", "islice", "product", "starmap", "zip_longest")
        ),
        *(
            BuiltinSummaryRule(name, kind.ENV_CONFIG_READ, emits_open_port=OpenPortKind.UNRESOLVED_CONFIG, propagates_default_arg_idx=1)
            for name in ("os.getenv", "os.environ.get")
        ),
        BuiltinSummaryRule("importlib.import_module", kind.REFLECTIVE_IMPORT, emits_open_port=OpenPortKind.DYNAMIC_EVAL),
        *(
            BuiltinSummaryRule(name, kind.DESERIALIZE, emits_open_port=OpenPortKind.DESERIALIZE_TAINT, mutates_reachable_args=True)
            for name in sorted(_DESERIALIZERS)
        ),
        *_concurrency_stdlib_rules(),
    )


@lru_cache(maxsize=3)
def _build_rules(tier: StdlibSummaryTier) -> Mapping[str, BuiltinSummaryRule]:
    rules = _builtin_rules()
    if tier is not StdlibSummaryTier.MINIMAL_BUILTINS:
        rules += _stdlib_rules()
    return MappingProxyType({rule.qualname: rule for rule in rules})


def find_builtin_declaration(
    rules: Mapping[str, BuiltinSummaryRule], qualname: str
) -> BuiltinSummaryRule | None:
    """Normalize recognized built-in method spellings without rewriting stdlib modules."""
    key = qualname.removeprefix("builtins.")
    if key.partition(".")[0] not in _BUILTIN_RECEIVERS:
        key = qualname
    return rules.get(key)


class BuiltinSummaryRegistry:
    """Build declaration rules on first use and reuse their frozen records."""

    def __init__(
        self, tier: PointerAnalysisOptions | StdlibSummaryTier = StdlibSummaryTier.TIER1_CORE_STDLIB
    ) -> None:
        """Start without materializing the declarations."""
        self._tier = tier
        self._rules: Mapping[str, BuiltinSummaryRule] | None = None

    def declarations(self) -> Mapping[str, BuiltinSummaryRule]:
        """Reuse the immutable declarations for the selected tier."""
        if self._rules is None:
            self._rules = _build_rules(
                self._tier.stdlib_summary_tier
                if isinstance(self._tier, PointerAnalysisOptions)
                else self._tier
            )
        return self._rules

    def lookup(self, qualname: str) -> BuiltinSummaryRule:
        """Return metadata for a canonical symbol or an open external rule."""
        rule = find_builtin_declaration(self.declarations(), qualname)
        if rule is not None:
            return rule
        port = OpenPortKind.DESERIALIZE_TAINT if qualname in _DESERIALIZERS else OpenPortKind.EXT_OPEN_TOP
        return BuiltinSummaryRule(
            qualname, BuiltinTransferKind.UNMODELED_NATIVE_EXT, emits_open_port=port, mutates_reachable_args=True
        )


def is_immutable_builtin_kind(kind: AtomKind) -> bool:
    """Return whether the atom kind is exempt from external mutation."""
    return kind in _IMMUTABLE_KINDS


def compute_mutable_escape_closure(
    root_atoms: Iterable[AtomId],
    heap_neighbors: Callable[[AtomId], Iterable[AtomId]],
    intern: SessionInternTable,
) -> tuple[AtomId, ...]:
    """Return mutable atoms and callable targets reachable from external arguments."""
    pending = list(dict.fromkeys(root_atoms))
    visited = set(pending)
    mutable = []
    cursor = 0
    while cursor < len(pending):
        atom_id = pending[cursor]
        cursor += 1
        atom = intern.get_atom(atom_id)
        readonly_container = atom.kind is AtomKind.INSTANCE and atom.class_qualname in {
            "builtins.tuple",
            "tuple",
            "builtins.frozenset",
            "frozenset",
        }
        callback = atom.kind in {AtomKind.FUNCTION, AtomKind.BUILTIN_FUNC}
        if not readonly_container and (callback or not is_immutable_builtin_kind(atom.kind)):
            mutable.append(atom_id)
        for neighbor in heap_neighbors(atom_id):
            if neighbor not in visited:
                visited.add(neighbor)
                pending.append(neighbor)
    return tuple(sorted(mutable))
