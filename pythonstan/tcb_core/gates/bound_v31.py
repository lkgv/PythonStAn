"""Recheck open, ordinary method proposals against native IR before argument binding.

Only a heuristic bound-method atom plus an open port can enter the target slot. No object
identity is invented. The optional coarse receiver is a class representative and the
corresponding first formal explicitly receives an uncertainty port.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir, telemetry as tm
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
    CallArguments,
    CallBindProcessor,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.protocols import SymbolIndexView, VerifiedSeedReceipt


class _SeedFacts(Protocol):
    def get_slot_val(self, slot: ids.SlotId, /) -> Value: ...
    def add_open_proposal(
        self, slot: ids.SlotId, hint: Value, first_formal: ids.SlotId | None = None
    ) -> bool: ...


class _SeedContext(Protocol):
    """Only the symbol index, interner and fact operations are needed here."""

    @property
    def sym_index(self) -> SymbolIndexView: ...

    @property
    def pt_solver(self) -> _SeedFacts: ...

    @property
    def intern(self) -> ids.SessionInternTable: ...


_Method = tuple[ir.IRScopeUnit, ir.IRLoadAttr, ir.IRScopeUnit, ir.IRScopeUnit]


@dataclass(frozen=True, slots=True)
class MethodProposal(VerifiedSeedReceipt):
    """The selector may ask for a method check. It never supplies the receiver."""

    coarse: bool = False


def request_method(receipt: VerifiedSeedReceipt, *, coarse: bool = False) -> MethodProposal:
    return MethodProposal(
        receipt.accepted, receipt.target_slot, receipt.verified_atom, None, coarse
    )


def shape(call: ir.IRCallStmt, sig: ir.ParamSigSpec) -> bool:
    if any(star for _, star in call.pos_args) or any(k is None for k, _ in call.kw_args):
        return False
    unknown = BoundArgument(Value.bottom())
    args = CallArguments(
        tuple(unknown for _ in call.pos_args),
        tuple((k, unknown) for k, _ in call.kw_args if k is not None),
    )
    defaults = {key: unknown for _, key in sig.default_init_vars}
    plan = CallBindProcessor().bind_call_arguments(sig, args, defaults, bound_self=unknown)
    return isinstance(plan, BindingPlan)


def _plain(owner: ir.IRScopeUnit | None, fn: ir.IRScopeUnit, label: str) -> bool:
    if owner is None or owner.kind is not ir.ScopeKind.CLASS or not fn.param_sig:
        return False
    if not (fn.param_sig.posonly_params or fn.param_sig.pos_or_kw_params):
        return False
    if label in {"__new__", "__init__", "__init_subclass__", "__class_getitem__"}:
        return False
    bindings = [s for s in owner.stmts if label in ir.stmt_write_vars(s)]
    return (
        len(bindings) == 1
        and isinstance(bindings[0], ir.IRFuncDef)
        and bindings[0].child_scope_id == fn.scope_id
        and not bindings[0].decorator_vars
    )


def _load(scope: ir.IRScopeUnit, call: ir.IRCallStmt, label: str) -> ir.IRLoadAttr | None:
    writers = [s for s in scope.stmts if call.func_var in ir.stmt_write_vars(s)]
    if len(writers) != 1 or not isinstance(writers[0], ir.IRLoadAttr):
        return None
    src = writers[0]
    if src.attr_name != label or src.stmt_id >= call.stmt_id:
        return None
    return src


def _first(fn: ir.IRScopeUnit) -> str:
    sig = fn.param_sig
    if sig is None:
        raise ValueError("Method has no parameter signature")
    return (sig.posonly_params + sig.pos_or_kw_params)[0]


class MethodAdmission:
    def __init__(self, session: _SeedContext, proposals: Sequence[VerifiedSeedReceipt]) -> None:
        self.records: list[tuple[str, int]] = []
        if not proposals:
            return
        self.intern = session.intern
        self.solver = session.pt_solver
        self.by_id = {
            sid: session.sym_index.get_scope_unit(sid)
            for sid in session.sym_index.scope_ids_in_project()
        }
        self.functions: defaultdict[str, list[ir.IRScopeUnit]] = defaultdict(list)
        self.calls: dict[int, tuple[ir.IRScopeUnit, ir.IRCallStmt]] = {}
        for sc in self.by_id.values():
            self.functions[sc.qualname].append(sc)
            for st in sc.stmts:
                if isinstance(st, ir.IRCallStmt):
                    self.calls[st.stmt_id] = (sc, st)
        self.values: dict[ids.SlotDescriptor, Value] = {}
        for slot in map(ids.SlotId, range(self.intern.slot_count())):
            d = self.intern.get_slot(slot)
            if not d.version_tag and d.kind in {
                ids.SlotKind.VAR,
                ids.SlotKind.PARAM,
                ids.SlotKind.CALL_TARGET_ANCHOR,
            }:
                self.values[d] = self.solver.get_slot_val(slot)

    def _receiver(
        self, scope: ir.IRScopeUnit, load: ir.IRLoadAttr, owner: str, coarse: bool
    ) -> tuple[ids.AtomId | None, str]:
        values = [
            self.values.get(ids.SlotDescriptor(k, scope.scope_id, load.base_var), Value.bottom())
            for k in (ids.SlotKind.VAR, ids.SlotKind.PARAM)
        ]
        atoms = {ids.AtomId(i) for v in values for i in v.all_known_atoms()}
        known = [a for a in atoms if self._matches(a, owner)]
        if len(known) == 1:
            return known[0], "seen"
        if not coarse or (atoms and not known and all(v.is_closed_exact() for v in values)):
            return None, "receiver refused"
        rep = ids.AtomDescriptor(ids.AtomKind.CLASS_REP, owner, class_qualname=owner)
        return self.intern.intern_atom(rep), "coarse"

    def _matches(self, atom: ids.AtomId, owner: str) -> bool:
        d = self.intern.get_atom(atom)
        return d.kind is ids.AtomKind.INSTANCE and d.class_qualname == owner

    def _method(self, slot: ids.SlotDescriptor, atom: ids.AtomId) -> _Method | None:
        desc = self.intern.get_atom(atom)
        target = self.functions.get(desc.qualname, ())
        if desc.kind is not ids.AtomKind.FUNCTION or len(target) != 1:
            return None
        fn = target[0]
        if fn.parent_scope_id is None or fn.param_sig is None or "." not in fn.qualname:
            return None
        label = fn.qualname.rsplit(".", 1)[1]
        owner = self.by_id.get(fn.parent_scope_id)
        if owner is None or not _plain(owner, fn, label) or slot.owner_id not in self.calls:
            return None
        scope, call = self.calls[slot.owner_id]
        load = _load(scope, call, label)
        if not load or not shape(call, fn.param_sig) or _first(fn) in fn.cell_vars:
            return None
        return scope, load, owner, fn

    def _reason(self, req: MethodProposal, atom: ids.AtomId, slot: ids.SlotDescriptor) -> str:
        if slot.kind is not ids.SlotKind.CALL_TARGET_ANCHOR or slot.version_tag:
            return "not call anchor"
        value = self.values.get(slot)
        if value is None or not value.omega_open:
            return "closed or missing anchor"
        result = self._method(slot, atom)
        if result is None:
            return "IR or signature refused"
        scope, load, owner, fn = result
        receiver, mode = self._receiver(scope, load, owner.qualname, req.coarse is True)
        if receiver is None:
            return mode
        if not self._inject(req.target_slot, StmtId(slot.owner_id), receiver, fn):
            return "closed or missing anchor"
        return mode

    def _inject(
        self, target: ids.SlotId, site: StmtId, receiver: ids.AtomId, fn: ir.IRScopeUnit
    ) -> bool:
        desc = ids.AtomDescriptor(ids.AtomKind.BOUND_METHOD, fn.qualname, receiver_atom=receiver)
        bound = self.intern.intern_atom(desc)
        port = self.intern.intern_port(
            ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_CONFIG, site)
        )
        opened = Value.from_open_port(port)
        hint = Value(v_heur=opened.v_heur.add(bound), omega_open=opened.omega_open)
        param = self.intern.intern_slot(
            ids.SlotDescriptor(ids.SlotKind.PARAM, fn.scope_id, _first(fn))
        )
        return self.solver.add_open_proposal(target, hint, param)

    def receiver_required(self, req: VerifiedSeedReceipt, atom: ids.AtomId) -> bool:
        """A symbol by itself cannot stand for a bound or decorated method.

        Recheck owner even for raw receipts from old callers. A project method
        cannot consume operands of an unrelated unbound call by coincidence.
        """
        if type(req) is MethodProposal:
            return True
        slot = self.intern.get_slot(req.target_slot)
        desc = self.intern.get_atom(atom)
        if slot.kind is not ids.SlotKind.CALL_TARGET_ANCHOR or desc.kind is not ids.AtomKind.FUNCTION:
            return False
        return any(
            fn.parent_scope_id is not None
            and (owner := self.by_id.get(fn.parent_scope_id)) is not None
            and owner.kind is ir.ScopeKind.CLASS
            for fn in self.functions.get(desc.qualname, ())
        )

    def install(self, req: VerifiedSeedReceipt, atom: ids.AtomId) -> int:
        slot = self.intern.get_slot(req.target_slot)
        reason = (
            self._reason(req, atom, slot) if type(req) is MethodProposal
            else "IR requires method binding"
        )
        self.records.append((reason, int(slot.owner_id)))
        return int(reason in ("coarse", "seen"))

    def report(self, metrics: tm.TelemetrySink) -> None:
        if self.records:
            metrics.record(
                tm.TelemetryEvent(
                    "Stage3_LLM", "method_binding", tm.TelemetryLevel.INFO, 0.0, tuple(self.records)
                )
            )
