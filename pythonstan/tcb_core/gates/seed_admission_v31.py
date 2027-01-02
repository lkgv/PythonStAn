"""Reconstruct admissions from current solver objects and ignore all proposed values."""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from typing import Protocol

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, protocols, telemetry as tm
from pythonstan.tcb_core.gates.bound_v31 import MethodAdmission, MethodProposal
from pythonstan.tcb_core.gates.decorated_seed_v31 import proposed_function
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as _Val


class _SeedState(Protocol):
    @property
    def sym_index(self) -> protocols.SymbolIndexView: ...

    @property
    def pt_solver(self) -> IncrementalPointsToSolver: ...

    @property
    def intern(self) -> ids.SessionInternTable: ...


def _valid_seed_atom(
    session: _SeedState, receipt: protocols.VerifiedSeedReceipt, allowed: set[ids.SlotId]
) -> ids.AtomId | None:
    atom, intern = receipt.verified_atom, session.intern
    if not (receipt.accepted and atom is not None and receipt.target_slot in allowed):
        return None
    if not 0 <= atom < intern.atom_count():
        return None
    if session.sym_index.resolve_qualname(intern.get_atom(atom).qualname) != atom:
        return None
    current = session.pt_solver.get_slot_val(receipt.target_slot)
    # A receipt may have been prepared against bottom or an earlier revision.
    if current.v_exact and current.is_closed_exact():
        return None
    if current.effective_tag(atom) is not None:
        return None
    return atom

def _seed_heuristic_bits(
    session: _SeedState, atom: ids.AtomId, slot: ids.SlotId, scopes: frozenset[ScopeId]
) -> AdaptiveBitSet:
    intern = session.intern
    heuristic = _Val.from_exact_atom(atom).v_exact
    atom_desc, slot_desc = intern.get_atom(atom), intern.get_slot(slot)
    if atom_desc.kind is not ids.AtomKind.CLASS or slot_desc.kind not in (
        ids.SlotKind.VAR,
        ids.SlotKind.PARAM,
    ):
        return heuristic
    inst_desc = ids.AtomDescriptor(
        ids.AtomKind.INSTANCE, atom_desc.qualname, StmtId(-1), atom_desc.qualname
    )
    inst_atom = intern.intern_atom(inst_desc)
    session.pt_solver._constructed_instances[inst_atom] = atom
    owner_id = ScopeId(slot_desc.owner_id)
    unit = session.sym_index.get_scope_unit(owner_id) if owner_id in scopes else None
    called = unit is not None and any(
        isinstance(st, ir.IRCallStmt) and st.func_var == slot_desc.key_label for st in unit.stmts
    )
    if not called and not slot_desc.key_label[:1].isupper():
        return _Val.from_exact_atom(inst_atom).v_exact
    return heuristic.add(inst_atom)

def _overrides(
    session: _SeedState, methods: MethodAdmission,
    group: Sequence[protocols.VerifiedSeedReceipt], allowed: set[ids.SlotId],
) -> bool:
    if not 2 <= len(group) <= 3:
        return False
    owners = set()
    slot = session.intern.get_slot(group[0].target_slot)
    for receipt in group:
        atom = _valid_seed_atom(session, receipt, allowed)
        if atom is None or type(receipt) is not MethodProposal:
            return False
        match = methods._method(slot, atom)
        if match is None:
            return False
        _, _, owner, _ = match
        cls = session.sym_index.resolve_qualname(owner.qualname)
        if cls is None:
            return False
        owners.add(cls)
    solver = session.pt_solver
    return len(owners) == len(group) and solver.declared_override_family(owners)


def _grouped(
    session: _SeedState, methods: MethodAdmission, receipts: Sequence[protocols.VerifiedSeedReceipt],
    allowed: set[ids.SlotId],
) -> tuple[protocols.VerifiedSeedReceipt, ...]:
    groups: defaultdict[ids.SlotId, list[protocols.VerifiedSeedReceipt]] = defaultdict(list)
    for receipt in receipts:
        if receipt.target_slot in allowed:
            groups[receipt.target_slot].append(receipt)
    result = []
    for slot, group in groups.items():
        if len(group) == 1 or _overrides(session, methods, group, allowed):
            result.extend(group)
        else:
            methods.records.append(("IR refused target group", session.intern.get_slot(slot).owner_id))
    return tuple(result)


def _ordinary(session, methods, receipt, atom, scopes):
    engine, table = session.pt_solver, session.intern
    slot = receipt.target_slot
    if engine._plan is not None and engine._plan.decorated_seeds:
        candidate = proposed_function(methods, table.get_atom(atom), table.get_slot(slot), engine)
        if candidate is not None:
            if engine.get_slot_val(slot).effective_tag(candidate) is not None:
                return 0
            engine.contracts.count("decorated_proposals")
            port = table.intern_port(ids.OpenBoundaryPort(
                ids.OpenPortKind.UNRESOLVED_CONFIG, StmtId(table.get_slot(slot).owner_id)
            ))
            unknown = _Val.from_open_port(port)
            hint = _Val(v_heur=unknown.v_heur.add(candidate), omega_open=unknown.omega_open)
            return int(engine.add_open_proposal(slot, hint))
    heuristic = _seed_heuristic_bits(session, atom, slot, scopes)
    return int(engine.add_open_proposal(slot, _Val(v_heur=heuristic)))


def apply_proposals(
    session: _SeedState, receipts: Sequence[protocols.VerifiedSeedReceipt],
    allowed: set[ids.SlotId], metrics: tm.TelemetrySink,
) -> int:
    scopes = frozenset(session.sym_index.scope_ids_in_project())
    applied = 0
    engine = session.pt_solver
    methods = MethodAdmission(session, receipts)
    eligible = receipts if engine._plan is None else _grouped(
        session, methods, receipts, allowed
    )
    for receipt in eligible:
        if (atom := _valid_seed_atom(session, receipt, allowed)) is None:
            continue
        if methods.receiver_required(receipt, atom):
            applied += methods.install(receipt, atom)
            continue
        applied += _ordinary(session, methods, receipt, atom, scopes)
    methods.report(metrics)
    return applied
