"""Native two-way call contexts for local SSA and flow-insensitive graphs.

Only lexical, frame-local transfers can be cloned. Heap contents, free cells and
global state are shared, so writes to them preclude this optimization. The two
return slots have no edge between them. Public queries join live versions.
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.call_bind_processor import BindingPlan
from pythonstan.tcb_core.global_base.constraints_stmts import InclusionConstraint
from pythonstan.tcb_core.lattice.intern_table import SlotDescriptor, SlotId, SlotKind
from pythonstan.tcb_core.options import SemanticRole

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Engine


_FRAME = frozenset({SlotKind.PARAM, SlotKind.VAR, SlotKind.RET})
_SITE = frozenset({SlotKind.CALL_TARGET_ANCHOR, SlotKind.PRODUCER_ANCHOR})
_LOCAL = (
    ir.IRAssignConst, ir.IRCopyVar, ir.IRLoadAttr, ir.IRLoadSubscr, ir.IRCallStmt,
    ir.IRReturnStmt, ir.IRJumpCond, ir.IRGoto, ir.IRRaiseStmt, ir.IRCatchExc,
)
SPECULATIVE_VERSION = (-1, 1)


def _eligible(s: Engine, u: ir.IRScopeUnit) -> bool:
    sig = u.param_sig
    if u.kind is not ir.ScopeKind.FUNCTION or sig is None or u.parent_scope_id is None:
        return False
    if u.scope_id in s._suspending or u.cell_bindings or u.free_bindings:
        return False
    if sig.vararg_name or sig.kwarg_name or not s._parameters(sig):
        return False
    return _local(s, u)


def _local(s: Engine, u: ir.IRScopeUnit) -> bool:
    role = s._context_selector.role(u)
    if len(u.stmts) > 96 and role not in (SemanticRole.HUB, SemanticRole.ROUTER):
        return False
    return all(
        isinstance(st, _LOCAL) and u.global_vars.isdisjoint(ir.stmt_write_vars(st))
        for st in u.stmts
    )


def _owner(s: Engine, key: SlotDescriptor) -> ScopeId | None:
    if key.version_tag:
        return None
    if key.kind in _FRAME:
        return ScopeId(key.owner_id)
    if key.kind in _SITE:
        return s._statement_scopes.get(StmtId(key.owner_id))
    return None


class ProvenanceFrames:
    def __init__(self) -> None:
        self.scopes: set[ScopeId] = set()
        self.active: set[ScopeId] = set()
        self.external: frozenset[ScopeId] = frozenset()
        self.clean: set[ScopeId] = set()
        self.supported: set[ScopeId] = set()
        self.mapping: dict[SlotId, SlotId] = {}
        self.owner: dict[SlotId, ScopeId] = {}
        self.shortcuts: set[StmtId] = set()
        self.routes: set[tuple[ScopeId, StmtId, int]] = set()
        self.results: dict[StmtId, SlotId] = {}

    def install(self, s: Engine) -> None:
        """Materialize local incidences before constructing the SCC worklist index."""
        if self.scopes or s._plan is None or not s._plan.split_provenance:
            return
        for u in s._scopes.values():
            if not _eligible(s, u) or u.param_sig is None:
                continue
            self.scopes.add(u.scope_id)
            for name in s._parameters(u.param_sig):
                s._variable(u, name)
            s._intern.intern_slot(SlotDescriptor(SlotKind.RET, u.scope_id, "return"))
        self._allocate(s)
        self._copy_structure(s)
        clones = [
            self._clone(it) for it in s._dynamic
            if it.scope_id in self.scopes and not it.synthetic_entry and not it.provenance_bit
        ]
        s._dynamic.extend(clones)

    def _allocate(self, s: Engine) -> None:
        for i in range(s._intern.slot_count()):
            slot = SlotId(i)
            key = s._intern.get_slot(slot)
            owner = _owner(s, key)
            if owner is not None and owner in self.scopes:
                self.owner[slot] = owner
                new = replace(key, version_tag=SPECULATIVE_VERSION)
                self.mapping[slot] = s._intern.intern_slot(new)

    def _copy_structure(self, s: Engine) -> None:
        for old, other in self.mapping.items():
            for value, cert in s._base_facts.get(old, ()):
                if cert is None:
                    s.add_base_fact(other, value)
        copies = [
            e for bucket in s._out_edges.values() for e in bucket
            if e.dst in self.mapping and e.cert_id is None
        ]
        for edge in copies:
            src = edge.src
            if self.owner.get(src) == self.owner[edge.dst]:
                src = self.mapping[src]
            s.add_edge(src, self.mapping[edge.dst], edge.kind)

    def _clone(self, it: InclusionConstraint) -> InclusionConstraint:
        def at(slot: SlotId) -> SlotId:
            return self.mapping[slot] if self.owner.get(slot) == it.scope_id else slot
        return replace(
            it, provenance_bit=1,
            src_slot=None if it.src_slot is None else at(it.src_slot),
            dst_slot=None if it.dst_slot is None else at(it.dst_slot),
            index_slot=None if it.index_slot is None else at(it.index_slot),
            anchor_slot=None if it.anchor_slot is None else at(it.anchor_slot),
            pos_arg_slots=tuple((at(v), star) for v, star in it.pos_arg_slots),
            kw_arg_slots=tuple((name, at(v)) for name, v in it.kw_arg_slots),
        )

    def live(self, item: InclusionConstraint) -> bool:
        if item.synthetic_entry or item.scope_id not in self.scopes:
            return True
        return item.scope_id in (self.active if item.provenance_bit else self.clean)

    def version(self, original: SlotId, bit: int) -> SlotId:
        return self.mapping.get(original, original) if bit else original

    def public_peer(self, slot: SlotId) -> SlotId | None:
        if self.owner.get(slot) in self.active:
            return self.mapping.get(slot)
        return None

    def speculative_only(self, uid: ScopeId) -> bool:
        """True when no supported entry exists for any active version of this body."""
        return uid in self.active and uid not in self.clean and uid not in self.supported

    def conditional(self, it: InclusionConstraint) -> bool:
        """A speculative frame may also have an independent exact entry with open data.

        That entry supports a body-local global or literal. It never promotes
        heuristic operands. The sticky bit still selects the speculative return.
        """
        return bool(it.provenance_bit and it.scope_id not in self.supported)

    def _activate(self, s, uid: ScopeId, bit: int, supported: bool) -> None:
        reached = self.active if bit else self.clean
        if uid not in reached:
            reached.add(uid)
            s._context_progress = True
        if bit and supported and uid not in self.supported:
            self.supported.add(uid)
            s._context_progress = True

    def route(
        self, s: Engine, it: InclusionConstraint, uid: ScopeId, exact: bool, plan: BindingPlan | None,
    ) -> int:
        if uid not in self.scopes:
            return 0
        target = s._slot(it.src_slot)
        bit = s._context_selector.provenance(
            it.provenance_bit, exact, bool(target.v_exact) and target.is_closed_exact(),
            plan is not None and not plan.has_open_args,
        )
        self._activate(s, uid, int(bit), exact and not self.conditional(it))
        self.routes.add((uid, it.stmt_id, int(bit)))
        if it.dst_slot is not None and not it.provenance_bit and not it.synthetic_entry:
            desc = s._intern.get_slot(it.dst_slot)
            if desc.kind is SlotKind.PRODUCER_ANCHOR and desc.owner_id == it.stmt_id:
                self.results[it.stmt_id] = it.dst_slot
        return int(bit)

    def reset(self) -> None:
        self.active.clear()
        self.active.update(self.external)
        self.clean.clear()
        self.supported.clear()
        self.shortcuts.clear()
        self.routes.clear()
        self.results.clear()

    def stats(self) -> dict[str, int]:
        return {
            "eligible_frames": len(self.scopes),
            "active_speculative": len(self.active),
            "active_exact": len(self.clean),
            "supported_open_entries": len(self.supported),
            "mixed_frames": len(self.active & self.clean),
            "provenance_routes": len(self.routes),
            "shortcut_sites": len(self.shortcuts),
        }
