"""Index dynamic heap/call constraints and select minimal dirty re-evaluation sets."""
from __future__ import annotations
from collections.abc import Iterable
from typing import TYPE_CHECKING, Final
from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core.global_base.constraint_builder import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.ir_nodes import ScopeKind
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet, bitset_from_ints
from pythonstan.tcb_core.lattice.intern_table import AtomId, AtomKind, SlotId, SlotKind
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver

_EMPTY_BITS: Final[AdaptiveBitSet] = AdaptiveBitSet.empty()
_EMPTY_PAIR: Final[tuple[AdaptiveBitSet, AdaptiveBitSet]] = (_EMPTY_BITS, _EMPTY_BITS)
_BOTTOM_VAL: Final[ProductLatticeVal] = ProductLatticeVal.bottom()
HEAP_SLOT_KINDS: Final[frozenset[SlotKind]] = frozenset({SlotKind.FIELD_CONST, SlotKind.FIELD_ANY, SlotKind.TUPLE_IDX, SlotKind.DICT_IDENTITY_KEY})
_PORT_KINDS: Final[frozenset[SlotKind]] = HEAP_SLOT_KINDS | {SlotKind.RET}
_STORE_KINDS: Final[frozenset[ConstraintKind]] = frozenset({ConstraintKind.STORE_ATTR, ConstraintKind.STORE_SUBSCR})
_LOAD_KINDS: Final[frozenset[ConstraintKind]] = frozenset({ConstraintKind.LOAD_ATTR, ConstraintKind.LOAD_SUBSCR})
_CALL_HOOKS: Final[frozenset[str]] = frozenset({"__init__", "__new__", "__call__", "__get__"})
_OPEN_SENTINEL: Final[tuple[str]] = ("OPEN_ONLY",)


class DynamicEvalIndex:
    """Per-fixpoint index mapping dirty slots and class cones to dynamic constraints."""

    __slots__ = ("attr_loads", "base_slots", "bound_by_recv", "by_input", "by_output", "by_scope", "calls", "class_scopes", "constructed_by_cls", "instances_by_cls_qual", "last_constructed_count", "last_indexed_atom", "loads_by_member", "pre_opened", "seen_calls", "seen_heap_atoms", "seen_loads", "seen_stores", "simple_loads", "starred_calls", "subscr_by_recv", "super_atoms", "untyped_instances")

    def __init__(self, class_scopes: frozenset[int]) -> None:
        self.by_input, self.by_output = dict[SlotId, list[int]](), dict[SlotId, list[int]]()
        self.by_scope, self.loads_by_member = dict[ScopeId, list[int]](), dict[str, list[int]]()
        self.subscr_by_recv, self.simple_loads = dict[SlotId, list[int]](), set[SlotId]()
        self.attr_loads, self.calls = list[int](), list[int]()
        self.starred_calls, self.base_slots = set[int](), set[SlotId]()
        self.class_scopes, self.pre_opened = class_scopes, False
        self.last_indexed_atom, self.last_constructed_count = 0, 0
        self.instances_by_cls_qual, self.constructed_by_cls = dict[str, set[int]](), dict[int, set[int]]()
        self.untyped_instances, self.super_atoms, self.bound_by_recv = set[int](), set[int](), dict[int, set[int]]()
        self.seen_loads, self.seen_stores, self.seen_calls = dict[int, tuple[object, ...]](), dict[int, tuple[object, ...]](), dict[int, tuple[object, ...]]()
        self.seen_heap_atoms: dict[SlotId, tuple[AdaptiveBitSet, AdaptiveBitSet]] = {}


class _DirtySelectionState:
    __slots__ = ("cls_members", "forced", "hit", "hook_cls", "mro_cls", "open_labels", "open_mro", "owners")

    def __init__(self) -> None:
        self.hit, self.forced = set[int](), set[int]()
        self.owners, self.open_mro = list[int](), False
        self.mro_cls, self.hook_cls = set[int](), set[int]()
        self.cls_members, self.open_labels = dict[int, set[str]](), set[str]()
def _has_known_atoms(val: ProductLatticeVal) -> bool:
    return True if not val.v_exact.is_empty() else not val.v_heur.is_empty()
def _slot_overlaps(solver: IncrementalPointsToSolver, slot: SlotId | None, mask: AdaptiveBitSet) -> bool:
    if slot is None:
        return False
    val = solver._slot(slot)
    return True if not val.v_exact.intersection(mask).is_empty() else not val.v_heur.intersection(mask).is_empty()
def _load_matches_cone(solver: IncrementalPointsToSolver, slot: SlotId | None, mask: AdaptiveBitSet) -> bool:
    if slot is None:
        return False
    val = solver._slot(slot)
    if val == _BOTTOM_VAL:
        return False
    return True if not val.omega_open.is_empty() else _slot_overlaps(solver, slot, mask)
def _has_star_arg(item: InclusionConstraint) -> bool:
    return any(st for _, st in item.pos_arg_slots) or any(k is None for k, _ in item.kw_arg_slots)
def _index_inputs(idx: int, item: InclusionConstraint, index: DynamicEvalIndex) -> None:
    dst_in = item.dst_slot if item.kind in _STORE_KINDS else None
    for slot in (item.src_slot, item.index_slot, dst_in, *(s for s, _ in item.pos_arg_slots), *(s for _, s in item.kw_arg_slots)):
        if slot is not None:
            index.by_input.setdefault(slot, []).append(idx)
    if item.dst_slot is not None and item.kind not in _STORE_KINDS:
        index.by_output.setdefault(item.dst_slot, []).append(idx)
def _index_dynamic_item(idx: int, item: InclusionConstraint, index: DynamicEvalIndex) -> None:
    index.by_scope.setdefault(item.scope_id, []).append(idx)
    _index_inputs(idx, item, index)
    if item.kind in _LOAD_KINDS:
        if item.kind is ConstraintKind.LOAD_ATTR:
            index.attr_loads.append(idx)
        elif item.src_slot is not None:
            index.subscr_by_recv.setdefault(item.src_slot, []).append(idx)
        if item.member_name and item.member_name != "*":
            index.loads_by_member.setdefault(item.member_name, []).append(idx)
    elif item.kind is ConstraintKind.CALL:
        index.calls.append(idx)
        if _has_star_arg(item):
            index.starred_calls.add(idx)
def _track_base_slot(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, slot: SlotId) -> None:
    sd = solver._intern.get_slot(slot)
    if sd.kind in (SlotKind.FIELD_CONST, SlotKind.TUPLE_IDX) and 0 <= sd.owner_id < solver._intern.atom_count():
        if solver._intern.get_atom(AtomId(sd.owner_id)).kind is AtomKind.CLASS and (sd.kind is SlotKind.TUPLE_IDX or sd.key_label == "__bases__"):
            index.base_slots.add(slot)
def _mark_simple_loads(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, slot_total: int) -> None:
    for dst, items in index.by_output.items():
        if len(items) == 1 and solver._dynamic[items[0]].kind in _LOAD_KINDS:
            it = solver._dynamic[items[0]]
            if (it.scope_id, it.stmt_id) not in solver._async_iteration_sites and (dst >= slot_total or solver._intern.get_slot(dst).kind is not SlotKind.CALL_TARGET_ANCHOR):
                index.simple_loads.add(dst)
def _sync_one_atom(aid: int, index: DynamicEvalIndex, kind: AtomKind, qual: str, cls_qual: str, recv: AtomId | None) -> None:
    if kind is AtomKind.INSTANCE:
        index.instances_by_cls_qual.setdefault(cls_qual, set()).add(aid) if cls_qual else index.untyped_instances.add(aid)
    elif kind is AtomKind.BUILTIN_FUNC and qual == "builtins.super":
        index.super_atoms.add(aid)
    elif kind is AtomKind.BOUND_METHOD and recv is not None:
        index.bound_by_recv.setdefault(int(recv), set()).add(aid)
def _sync_atom_tables(solver: IncrementalPointsToSolver, index: DynamicEvalIndex) -> None:
    atom_total = solver._intern.atom_count()
    for aid in range(index.last_indexed_atom, atom_total):
        ad = solver._intern.get_atom(AtomId(aid))
        _sync_one_atom(aid, index, ad.kind, ad.qualname, ad.class_qualname, ad.receiver_atom)
    index.last_indexed_atom = atom_total
    if len(solver._constructed_instances) != index.last_constructed_count:
        by_cls: dict[int, set[int]] = {}
        for inst, runtime in solver._constructed_instances.items():
            by_cls.setdefault(int(runtime), set()).add(int(inst))
        index.constructed_by_cls, index.last_constructed_count = by_cls, len(solver._constructed_instances)
def build_dynamic_index(solver: IncrementalPointsToSolver) -> DynamicEvalIndex:
    """Build per-slot and per-atom lookup tables for incremental dynamic evaluation."""
    index = DynamicEvalIndex(frozenset(int(s) for s, u in solver._scopes.items() if u.kind is ScopeKind.CLASS))
    for idx, item in enumerate(solver._dynamic):
        _index_dynamic_item(idx, item, index)
    slot_total = solver._intern.slot_count()
    _mark_simple_loads(solver, index, slot_total)
    for slot, val in solver._vals.items():
        if 0 <= slot < slot_total:
            if solver._intern.get_slot(slot).kind in _PORT_KINDS:
                index.seen_heap_atoms[slot] = (val.v_exact, val.v_heur)
            _track_base_slot(solver, index, slot)
    _sync_atom_tables(solver, index)
    return index
def _cone_with_instances(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, cone: set[int]) -> AdaptiveBitSet:
    _sync_atom_tables(solver, index)
    atom_total = solver._intern.atom_count()
    targets = set(cone) | index.untyped_instances | index.super_atoms
    for cls_id in cone:
        if 0 <= cls_id < atom_total:
            targets.update(index.instances_by_cls_qual.get(solver._intern.get_atom(AtomId(cls_id)).qualname, ()))
        targets.update(index.constructed_by_cls.get(cls_id, ()))
    bound: set[int] = set()
    for recv_id in targets:
        bound.update(index.bound_by_recv.get(recv_id, ()))
    targets.update(bound)
    return bitset_from_ints(targets)
def _expand_class_cone(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, seeds: set[int]) -> AdaptiveBitSet:
    children: dict[int, set[int]] = {}
    for slot in index.base_slots:
        val = solver._slot(slot)
        if _has_known_atoms(val):
            owner = solver._intern.get_slot(slot).owner_id
            for base in val.all_known_atoms():
                children.setdefault(base, set()).add(owner)
    cone, stack = set(seeds), list(seeds)
    while stack:
        for sub in children.get(stack.pop(), ()):
            if sub not in cone:
                cone.add(sub)
                stack.append(sub)
    return _cone_with_instances(solver, index, cone)
def _forward_port_only(solver: IncrementalPointsToSolver, slot: SlotId, index: DynamicEvalIndex, forced: set[int], is_ret: bool) -> bool:
    val = solver._slot(slot)
    key = (val.v_exact, val.v_heur)
    prev = index.seen_heap_atoms.get(slot, _EMPTY_PAIR)
    index.seen_heap_atoms[slot] = key
    if prev != key:
        return False
    if val.omega_open:
        port_val = ProductLatticeVal(omega_open=val.omega_open)
        for dep_dst in solver._dependencies.get(slot, ()):
            if is_ret or dep_dst in index.simple_loads:
                if dep_dst not in solver._suspended_coarse_edges:
                    solver._join_into(dep_dst, port_val)
            else:
                forced.update(index.by_output.get(dep_dst, ()))
    return True
def _classify_heap_change(solver: IncrementalPointsToSolver, slot: SlotId, index: DynamicEvalIndex, state: _DirtySelectionState) -> bool:
    _track_base_slot(solver, index, slot)
    if _forward_port_only(solver, slot, index, state.forced, False):
        return True
    desc = solver._intern.get_slot(slot)
    is_cls = 0 <= desc.owner_id < solver._intern.atom_count() and solver._intern.get_atom(AtomId(desc.owner_id)).kind is AtomKind.CLASS
    if desc.kind is SlotKind.FIELD_CONST:
        if desc.key_label == "__bases__":
            if is_cls:
                state.mro_cls.add(desc.owner_id)
            else:
                state.open_mro = True
            return False
        if is_cls:
            state.cls_members.setdefault(desc.owner_id, set()).add(desc.key_label)
            if desc.key_label in _CALL_HOOKS:
                state.hook_cls.add(desc.owner_id)
        if AtomId(desc.owner_id) in solver._dictionary_layouts:
            state.owners.append(desc.owner_id)
        return False
    state.owners.append(desc.owner_id)
    if is_cls and desc.kind is SlotKind.TUPLE_IDX:
        state.mro_cls.add(desc.owner_id)
    return False
def _classify_class_var(solver: IncrementalPointsToSolver, owner_id: int, label: str, state: _DirtySelectionState) -> None:
    cls_u = solver._scopes.get(ScopeId(owner_id))
    cls_a = solver._sym_index.resolve_qualname(cls_u.qualname) if cls_u else None
    if cls_a is not None:
        state.cls_members.setdefault(int(cls_a), set()).add(label)
        if label in _CALL_HOOKS:
            state.hook_cls.add(int(cls_a))
        return
    state.open_labels.add(label)
    if label in _CALL_HOOKS:
        state.open_mro = True
def _route_dirty_slot(solver: IncrementalPointsToSolver, slot: SlotId, index: DynamicEvalIndex, state: _DirtySelectionState) -> None:
    state.hit.update(index.by_input.get(slot, ()))
    non_recv = True
    if 0 <= slot < solver._intern.slot_count():
        desc = solver._intern.get_slot(slot)
        if desc.kind is SlotKind.RET:
            if _forward_port_only(solver, slot, index, state.forced, True):
                return
        elif desc.kind is SlotKind.VAR and desc.owner_id in index.class_scopes:
            _classify_class_var(solver, desc.owner_id, desc.key_label, state)
        elif desc.kind in HEAP_SLOT_KINDS:
            if _classify_heap_change(solver, slot, index, state):
                return
        else:
            non_recv = desc.kind is SlotKind.VERSIONED_PROD
    target = state.forced if non_recv else state.hit
    for dep_dst in solver._dependencies.get(slot, ()):
        target.update(index.by_output.get(dep_dst, ()))
def _apply_member_effects(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, state: _DirtySelectionState) -> None:
    for label in state.open_labels:
        state.forced.update(index.loads_by_member.get(label, ()))
    for cls_id, labels in state.cls_members.items():
        cone = _expand_class_cone(solver, index, {cls_id})
        for label in labels:
            for idx in index.loads_by_member.get(label, ()):
                if _load_matches_cone(solver, solver._dynamic[idx].src_slot, cone):
                    state.forced.add(idx)
def _apply_mro_effects(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, state: _DirtySelectionState) -> None:
    if state.open_mro:
        for idx in (*index.attr_loads, *index.calls):
            if solver._slot(solver._dynamic[idx].src_slot) != _BOTTOM_VAL:
                state.forced.add(idx)
        return
    if state.mro_cls:
        m_mask = _expand_class_cone(solver, index, state.mro_cls)
        for idx in index.attr_loads:
            if _slot_overlaps(solver, solver._dynamic[idx].src_slot, m_mask):
                state.forced.add(idx)
    if state.mro_cls or state.hook_cls:
        c_mask = _expand_class_cone(solver, index, state.mro_cls | state.hook_cls)
        for idx in index.calls:
            if _slot_overlaps(solver, solver._dynamic[idx].src_slot, c_mask):
                state.forced.add(idx)
def _apply_owner_effects(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, state: _DirtySelectionState) -> None:
    o_mask = bitset_from_ints(state.owners)
    for recv, sub_ids in index.subscr_by_recv.items():
        if _slot_overlaps(solver, recv, o_mask):
            state.forced.update(sub_ids)
    for idx in index.starred_calls:
        it = solver._dynamic[idx]
        stars = (*(s for s, st in it.pos_arg_slots if st), *(s for k, s in it.kw_arg_slots if k is None))
        if any(_slot_overlaps(solver, s, o_mask) for s in stars):
            state.forced.add(idx)
def select_affected_items(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, dirty: set[SlotId], resumed: frozenset[ScopeId]) -> tuple[list[int], set[int]]:
    """Select dynamic constraints impacted by dirty slots, class cones, and container writes."""
    state = _DirtySelectionState()
    for sid in resumed:
        state.forced.update(index.by_scope.get(sid, ()))
    for slot in dirty:
        _route_dirty_slot(solver, slot, index, state)
    _apply_member_effects(solver, index, state)
    _apply_mro_effects(solver, index, state)
    if state.owners:
        _apply_owner_effects(solver, index, state)
    state.hit.update(state.forced)
    return sorted(state.hit), state.forced
def _eval_call_indexed(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, idx: int, item: InclusionConstraint, allow_fast: bool) -> None:
    callee = solver._slot(item.src_slot)
    if item.generator_body is None:
        if callee == _BOTTOM_VAL:
            return
        if not _has_known_atoms(callee):
            if allow_fast and index.seen_calls.get(idx) == _OPEN_SENTINEL:
                return
            index.seen_calls[idx] = _OPEN_SENTINEL
            solver._call(item, final=False)
            return
    key = (callee, *(solver._slot(s) for s, _ in item.pos_arg_slots), *(solver._slot(s) for _, s in item.kw_arg_slots))
    if allow_fast and index.seen_calls.get(idx) == key:
        return
    index.seen_calls[idx] = key
    solver._call(item, final=False)
def _eval_load_indexed(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, idx: int, item: InclusionConstraint, allow_fast: bool) -> None:
    known = solver._slot(item.src_slot)
    if known == _BOTTOM_VAL:
        return
    iv = solver._slot(item.index_slot) if item.kind is ConstraintKind.LOAD_SUBSCR else _BOTTOM_VAL
    lkey = (known.v_exact, known.v_heur, iv.v_exact, iv.v_heur)
    if allow_fast and index.seen_loads.get(idx) == lkey:
        ports = known.omega_open.union(iv.omega_open) if item.kind is ConstraintKind.LOAD_SUBSCR else known.omega_open
        if ports and item.dst_slot is not None:
            solver._derive(item.dst_slot, ProductLatticeVal(omega_open=ports), item.src_slot, item.index_slot)
        return
    index.seen_loads[idx] = lkey
    solver._heap(item)
def _eval_one_indexed(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, idx: int, item: InclusionConstraint, allow_fast: bool) -> None:
    if item.kind is ConstraintKind.CALL:
        _eval_call_indexed(solver, index, idx, item, allow_fast)
        return
    if item.kind in _LOAD_KINDS and item.src_slot is not None:
        _eval_load_indexed(solver, index, idx, item, allow_fast)
        return
    if item.kind in _STORE_KINDS and item.dst_slot is not None:
        recv = solver._slot(item.dst_slot)
        if not _has_known_atoms(recv):
            return
        skey = (recv.v_exact, recv.v_heur, solver._slot(item.src_slot), len(solver._mutable_module_classes))
        if allow_fast and index.seen_stores.get(idx) == skey:
            return
        index.seen_stores[idx] = skey
    solver._heap(item)
def eval_indexed_batch(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, indices: Iterable[int], forced: set[int] | None, dormant: frozenset[ScopeId]) -> None:
    """Re-evaluate selected dynamic constraints with fast-path caching where unforced."""
    for idx in indices:
        item = solver._dynamic[idx]
        if item.scope_id not in dormant:
            _eval_one_indexed(solver, index, idx, item, forced is not None and idx not in forced)
    solver._project_super_operations(dormant)
def pre_open_bottom_calls(solver: IncrementalPointsToSolver, index: DynamicEvalIndex, dormant: frozenset[ScopeId]) -> None:
    """Open unsettled bottom call sites once prior to final call-evidence publication."""
    if index.pre_opened:
        return
    index.pre_opened = True
    for idx in index.calls:
        it = solver._dynamic[idx]
        if it.scope_id not in dormant and it.generator_body is None:
            args = (*(s for s, _ in it.pos_arg_slots), *(s for _, s in it.kw_arg_slots))
            if solver._slot(it.src_slot) == _BOTTOM_VAL or (it.dst_slot is not None and solver._slot(it.dst_slot) == _BOTTOM_VAL) or any(solver._slot(s) == _BOTTOM_VAL for s in args):
                solver._call(it, final=True)
