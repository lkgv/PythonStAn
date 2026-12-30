"""Immutable local execution state, trusted updates, and loop widening."""

from __future__ import annotations

from collections.abc import Callable, Set
from dataclasses import KW_ONLY, dataclass, field, replace
from enum import Enum, IntEnum
from functools import partial, total_ordering
from operator import attrgetter
from typing import Literal, NewType, TypeAlias, TypeVar

from pythonstan.graph.cfg_model import CellId, EdgeGuardSpec, ScopeId, StmtId
from pythonstan.tcb_core import options
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenPortKind,
    PortId,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
    make_environment_join,
)
from pythonstan.tcb_core.local_refine.domains import merge_scalar_facts
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import DictMapVal
from pythonstan.tcb_core.local_refine.domains.scalar_domains import ScalarFactBundle
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import TupleDisjVal
from pythonstan.utils.immutable_map import (
    Comparable,
    ImmutableMap,
    ImmutableSet,
    immutable_map_from_pairs,
    merge_immutable_maps,
)

WriteEventId = NewType("WriteEventId", int)
_HeapEntry: TypeAlias = tuple[ProductLatticeVal, ImmutableSet[WriteEventId]]
_Heap: TypeAlias = ImmutableMap["FieldSlotKey", _HeapEntry]
_BitSetKey: TypeAlias = tuple[tuple[int, ...], tuple[tuple[int, int], ...]]
_EnvKey: TypeAlias = tuple[tuple[str, tuple[_BitSetKey, ...]], ...]
_K = TypeVar("_K", bound=Comparable)
_Fact = TypeVar("_Fact")
_DEFAULT_OPTIONS = options.AbstractInterpOptions()
_BOTTOM = ProductLatticeVal.bottom()
_BITSET_KEY = attrgetter("inline", "blocks")
_TYPED_EXCEPTION = options.ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING


class AllocCount(IntEnum):
    """Saturated allocation count on an abstract execution path."""

    ZERO = 0
    ONE = 1
    OMEGA = 2

    def sat_add(self, other: AllocCount) -> AllocCount:
        """Add co-existing counts with two or more represented by OMEGA."""
        return AllocCount(min(2, int(self) + int(other)))

    def join_max(self, other: AllocCount) -> AllocCount:
        """Join counts from alternative control-flow paths."""
        return AllocCount(max(int(self), int(other)))


class GenPhaseKind(Enum):
    """Generator activation phases before, during, and after execution."""

    CREATED = "Created"
    SUSPENDED = "Suspended"
    EXHAUSTED = "Exhausted"


@total_ordering
@dataclass(frozen=True, slots=True)
class GenActivationPhase:
    """Immutable generator continuation with a deterministic structural order."""

    phase: GenPhaseKind
    resume_stmt_id: StmtId | None = None
    saved_env: ImmutableMap[str, ProductLatticeVal] = field(default_factory=ImmutableMap.empty)

    def __lt__(self, other: GenActivationPhase) -> bool:
        """Compare phase, resume site, and saved environment by structural value."""
        return self._order_key() < other._order_key()

    def __hash__(self) -> int:
        """Hash semantic fields across either saved environment backend."""
        return hash((self.phase, self.resume_stmt_id, self.saved_env.items()))

    def _order_key(self) -> tuple[str, tuple[bool, int], _EnvKey]:
        resume = self.resume_stmt_id
        resume_key = resume is not None, int(resume) if resume is not None else 0
        environment = tuple(
            (name, tuple(map(_BITSET_KEY, (value.v_exact, value.v_heur, value.omega_open))))
            for name, value in self.saved_env.items()
        )
        return self.phase.value, resume_key, environment


@dataclass(frozen=True, slots=True, order=True)
class FieldSlotKey:
    """Name an exact or unknown field on an abstract heap object."""

    owner_atom: AtomId
    key_kind: Literal["attr", "const_key", "any_key", "tuple_idx", "iterator"]
    key_name: str


@dataclass(frozen=True, slots=True)
class LocalExecState:
    """Persistent local facts. Missing composite entries denote unknown values."""

    env_map: ImmutableMap[tuple[ScopeId, str], ProductLatticeVal]
    heap_ver_map: _Heap
    cell_map: ImmutableMap[CellId, _HeapEntry]
    gen_phase_map: ImmutableMap[AtomId, ImmutableSet[GenActivationPhase]]
    alloc_counts: ImmutableMap[AtomId, AllocCount]
    live_class_map: ImmutableMap[AtomId, AdaptiveBitSet]
    path_guards: tuple[StmtId | EdgeGuardSpec, ...] = ()
    _: KW_ONLY
    scalar_map: ImmutableMap[tuple[ScopeId, str], ScalarFactBundle] = field(
        default_factory=ImmutableMap.empty
    )
    tuple_map: ImmutableMap[AtomId, TupleDisjVal] = field(default_factory=ImmutableMap.empty)
    dict_map: ImmutableMap[AtomId, DictMapVal] = field(default_factory=ImmutableMap.empty)
    partition_tag: str = ""

    def read_typed_exception(
        self, opts: options.AbstractInterpOptions, scope: ScopeId, capture: str
    ) -> ProductLatticeVal | None:
        """Read the caller-authenticated exception capture only in typed mode."""
        if opts.exception_precision_mode is _TYPED_EXCEPTION:
            return self.env_map.get((scope, capture))
        return None

    def class_namespace_events(self, owner: AtomId) -> ImmutableSet[WriteEventId] | None:
        """Recover a single untouched class publication's write evidence."""
        heap = self.heap_ver_map
        stamp = heap.get(FieldSlotKey(owner, "tuple_idx", "$class_namespace"))
        bases = heap.get(FieldSlotKey(owner, "attr", "__bases__"))
        if stamp is None or bases is None or FieldSlotKey(owner, "any_key", "*") in heap:
            return None
        value, events = stamp
        if value != _BOTTOM:
            return None
        return events if len(events) == 1 and bases[1] == events else None


@dataclass(frozen=True, slots=True)
class ThreeChannelExit:
    """Local execution outcomes for the three control-flow channels."""

    normal: LocalExecState | None = None
    exception: LocalExecState | None = None
    suspended_yield: LocalExecState | None = None


def _unique_exact(val: ProductLatticeVal) -> AtomId | None:
    if val.is_closed_exact() and len(val.v_exact) == 1:
        return AtomId(next(iter(val.v_exact)))
    return None


def _precise_field_key(
    owner: AtomId,
    fixed_attr: str | None,
    key_val: ProductLatticeVal | None,
    intern: SessionInternTable,
) -> FieldSlotKey | None:
    if fixed_attr is not None:
        return FieldSlotKey(owner, "attr", fixed_attr)
    key = _unique_exact(key_val) if key_val is not None else None
    if key is None:
        return None
    descriptor = intern.get_atom(key)
    if descriptor.kind is AtomKind.CONST_NONE or (
        descriptor.const_val is not None
        and descriptor.kind
        in {AtomKind.CONST_INT, AtomKind.CONST_BOOL, AtomKind.CONST_STR, AtomKind.CONST_BYTES}
    ):
        return FieldSlotKey(owner, "const_key", repr(descriptor.const_val))
    return None


def can_strong_update(
    state: LocalExecState,
    recv_val: ProductLatticeVal,
    fixed_attr: str | None,
    key_val: ProductLatticeVal | None,
    has_mro_data_desc_or_custom_setattr: bool,
    intern: SessionInternTable,
) -> FieldSlotKey | None:
    """Return the exact writable key only when all five safety conditions hold."""
    owner = _unique_exact(recv_val)
    if owner is None or has_mro_data_desc_or_custom_setattr:
        return None
    if state.alloc_counts.get(owner) is not AllocCount.ONE:
        return None
    any_field = state.heap_ver_map.get(FieldSlotKey(owner, "any_key", "*"))
    if any_field is not None and any(
        intern.get_port(PortId(port)).kind is OpenPortKind.EXTERNAL_MUT
        for port in any_field[0].omega_open
    ):
        return None
    return _precise_field_key(owner, fixed_attr, key_val, intern)


def classify_subscript_write(
    recv: ProductLatticeVal,
    strong: FieldSlotKey | None,
    intern: SessionInternTable,
    *,
    state: LocalExecState | None = None,
) -> tuple[FieldSlotKey | None, bool]:
    """Classify writes with a slot from the same state, or the legacy empty-only caller."""
    owner = _unique_exact(recv)
    if owner is None:
        return None, False
    atom = intern.get_atom(owner)
    if atom.kind is not AtomKind.INSTANCE or atom.alloc_stmt_id is None:
        return None, False
    kind = atom.qualname if atom.qualname == atom.class_qualname else ""
    if kind == "builtins.dict":
        return strong, False
    if kind in ("builtins.tuple", "builtins.set", "builtins.slice"):
        return None, True
    if state is None or kind != "builtins.list":
        return None, kind == "builtins.list" and strong is not None
    return None, strong is not None and _list_must_be_empty(state.tuple_map.get(owner))


def _list_must_be_empty(shape: TupleDisjVal | None) -> bool:
    if shape is None or any(alt.elems for alt in shape.exact_alts):
        return False
    tail = shape.summary
    return bool(shape.exact_alts) if tail is None else (not tail.prefix and tail.max_tail == 0)


_STATIC_ATOM_KINDS = frozenset(
    {
        AtomKind.MODULE,
        AtomKind.CONST_NONE,
        AtomKind.CONST_BOOL,
        AtomKind.CONST_INT,
        AtomKind.CONST_FLOAT,
        AtomKind.CONST_STR,
        AtomKind.CONST_BYTES,
    }
)


def initial_atom_alloc_count(
    atom_desc: AtomDescriptor,
    in_loop_alloc_sites: Set[StmtId],
    *,
    unique_alloc_sites: Set[StmtId] = frozenset(),
) -> AllocCount:
    """Seed singletons only for stable atoms or independently unique executions."""
    if atom_desc.kind in _STATIC_ATOM_KINDS:
        return AllocCount.ONE
    site = atom_desc.alloc_stmt_id
    can_be_single = atom_desc.kind in {AtomKind.CLASS, AtomKind.FUNCTION, AtomKind.INSTANCE}
    unique = site is not None and site in unique_alloc_sites and site not in in_loop_alloc_sites
    return AllocCount.ONE if can_be_single and unique else AllocCount.OMEGA


def record_allocation(state: LocalExecState, atom: AtomId) -> LocalExecState:
    """Record one more allocation of this abstract object."""
    count = state.alloc_counts.get(atom) or AllocCount.ZERO
    return replace(state, alloc_counts=state.alloc_counts.put(atom, count.sat_add(AllocCount.ONE)))


def weaken_allocations(state: LocalExecState) -> LocalExecState:
    """Drop singleton strength when unknown effects or budget overflow permit interference."""
    counts = state.alloc_counts
    pairs = counts.items()
    unchanged = all(count is not AllocCount.ONE for _, count in pairs)
    if unchanged and counts.backend_kind() is ImmutableMap.empty().backend_kind():
        return state
    weakened = ((atom, count.sat_add(count)) for atom, count in pairs)
    return replace(state, alloc_counts=immutable_map_from_pairs(weakened))


def _common_prefix(left: tuple[_Fact, ...], right: tuple[_Fact, ...]) -> tuple[_Fact, ...]:
    prefix = []
    for lhs, rhs in zip(left, right, strict=False):
        if lhs != rhs:
            break
        prefix.append(lhs)
    return tuple(prefix)


def _merge_known_facts(
    left: ImmutableMap[_K, _Fact],
    right: ImmutableMap[_K, _Fact],
    merge: Callable[[_Fact, _Fact], _Fact],
) -> ImmutableMap[_K, _Fact]:
    if left is right:
        return left
    retained = [
        (key, before if before is incoming else merge(before, incoming))
        for key, before in left.items()
        if (incoming := right.get(key)) is not None
    ]
    return immutable_map_from_pairs(retained) if retained else ImmutableMap.empty()


def _join_heap_entry(
    previous: _HeapEntry, incoming: _HeapEntry, norm: ConstantQuotientNormalizer
) -> _HeapEntry:
    return previous[0].join(incoming[0], norm), previous[1].union(incoming[1])


def write_weak_heap_entry(
    state: LocalExecState, key: FieldSlotKey, entry: _HeapEntry, norm: ConstantQuotientNormalizer
) -> LocalExecState:
    """Record a possible field write without discarding prior evidence."""
    heap = state.heap_ver_map
    previous = heap.get(key)
    merged = entry if previous is None else _join_heap_entry(previous, entry, norm)
    return replace(state, heap_ver_map=heap.put(key, merged))


def join_local_states(
    s1: LocalExecState | None,
    s2: LocalExecState | None,
    norm: ConstantQuotientNormalizer,
    *,
    opts: options.AbstractInterpOptions = _DEFAULT_OPTIONS,
) -> LocalExecState | None:
    """Join feasible paths and forget shapes missing from either input."""
    if s1 is None or s2 is None:
        return s2 if s1 is None else s1
    return _merge_states(s1, s2, norm, opts)


def _merge_states(
    s1: LocalExecState,
    s2: LocalExecState,
    norm: ConstantQuotientNormalizer,
    opts: options.AbstractInterpOptions,
    *,
    widen: bool = False,
) -> LocalExecState:
    join_value = make_environment_join(norm)
    join_heap = partial(_join_heap_entry, norm=norm)
    tuples = partial(TupleDisjVal.widen if widen else TupleDisjVal.join, opts=opts, norm=norm)
    dicts = partial(DictMapVal.join, opts=opts, norm=norm)
    scalars = partial(merge_scalar_facts, opts=opts, widen=widen)
    return LocalExecState(
        merge_immutable_maps(s1.env_map, s2.env_map, join_value),
        merge_immutable_maps(s1.heap_ver_map, s2.heap_ver_map, join_heap),
        merge_immutable_maps(s1.cell_map, s2.cell_map, join_heap),
        merge_immutable_maps(s1.gen_phase_map, s2.gen_phase_map, ImmutableSet.union),
        merge_immutable_maps(s1.alloc_counts, s2.alloc_counts, AllocCount.join_max),
        merge_immutable_maps(s1.live_class_map, s2.live_class_map, AdaptiveBitSet.union),
        _common_prefix(s1.path_guards, s2.path_guards),
        scalar_map=(
            ImmutableMap.empty()
            if opts.scalar_domain_level is options.ScalarDomainLevel.ATOMS_ONLY
            else _merge_known_facts(s1.scalar_map, s2.scalar_map, scalars)
        ),
        tuple_map=_merge_known_facts(s1.tuple_map, s2.tuple_map, tuples),
        dict_map=_merge_known_facts(s1.dict_map, s2.dict_map, dicts),
        partition_tag=s1.partition_tag if s1.partition_tag == s2.partition_tag else "",
    )


def _widen_heap(previous: _Heap, joined: _Heap, norm: ConstantQuotientNormalizer) -> _Heap:
    new_counts: dict[AtomId, int] = {}
    items = joined.items()
    for key, _ in items:
        if key.key_kind == "const_key" and key not in previous:
            new_counts[key.owner_atom] = new_counts.get(key.owner_atom, 0) + 1
    owners = {owner for owner, count in new_counts.items() if count > 16}
    if not owners:
        return joined
    heap = joined
    for key, entry in items:
        if key.key_kind != "const_key" or key.owner_atom not in owners:
            continue
        target = FieldSlotKey(key.owner_atom, "any_key", "*")
        old = heap.get(target)
        merged = entry if old is None else _join_heap_entry(old, entry, norm)
        heap = heap.remove(key).put(target, merged)
    return heap


def widen_local_states(
    prev: LocalExecState,
    curr: LocalExecState,
    iter_idx: int,
    norm: ConstantQuotientNormalizer,
    widening_delay: int | None = None,
    *,
    opts: options.AbstractInterpOptions = _DEFAULT_OPTIONS,
) -> LocalExecState:
    """Join until the effective delay, then widen growing facts."""
    if iter_idx < (opts.widening_delay if widening_delay is None else widening_delay):
        return _merge_states(prev, curr, norm, opts)
    joined = _merge_states(prev, curr, norm, opts, widen=True)
    counts = joined.alloc_counts
    for aid, count in counts.items():
        if count is AllocCount.ONE and prev.alloc_counts.get(aid) in (None, AllocCount.ZERO):
            counts = counts.put(aid, AllocCount.OMEGA)
    return replace(
        joined,
        heap_ver_map=_widen_heap(prev.heap_ver_map, joined.heap_ver_map, norm),
        alloc_counts=counts,
    )


def _narrow_known_facts(
    widened: ImmutableMap[_K, _Fact],
    incoming: ImmutableMap[_K, _Fact],
    join: Callable[[_Fact, _Fact], _Fact],
) -> ImmutableMap[_K, _Fact]:
    result = widened
    for key, fact in incoming.items():
        before = widened.get(key)
        if before is None or join(before, fact) == before:
            result = result.put(key, fact)
    return result


def narrow_local_states(
    widened: LocalExecState,
    incoming: LocalExecState,
    norm: ConstantQuotientNormalizer,
    *,
    opts: options.AbstractInterpOptions = _DEFAULT_OPTIONS,
) -> LocalExecState:
    """Recover composite facts only when the loop image refines them."""
    tuples = partial(TupleDisjVal.join, opts=opts, norm=norm)
    dicts = partial(DictMapVal.join, opts=opts, norm=norm)
    scalars = partial(merge_scalar_facts, opts=opts, widen=False)
    return replace(
        widened,
        scalar_map=(
            widened.scalar_map
            if opts.scalar_domain_level is options.ScalarDomainLevel.ATOMS_ONLY
            else _narrow_known_facts(widened.scalar_map, incoming.scalar_map, scalars)
        ),
        tuple_map=_narrow_known_facts(widened.tuple_map, incoming.tuple_map, tuples),
        dict_map=_narrow_known_facts(widened.dict_map, incoming.dict_map, dicts),
    )
