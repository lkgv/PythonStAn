"""In-memory implementations of the frozen cross-component contracts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from pythonstan.graph.cfg_model import ControlFlowGraph, ScopeId, StmtId
from pythonstan.tcb_core.ir_nodes import IRScopeUnit
from pythonstan.tcb_core.lattice.intern_table import AtomDescriptor, AtomId, SlotId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal


@dataclass(slots=True)
class StubSymbolIndexView:
    """Fixture-populated symbols, scopes, and graphs."""

    qualnames: dict[str, AtomId] = field(default_factory=dict)
    scope_units: dict[ScopeId, IRScopeUnit] = field(default_factory=dict)
    cfgs: dict[ScopeId, ControlFlowGraph] = field(default_factory=dict)
    modules: tuple[str, ...] = ()

    def resolve_qualname(self, qual_spec: str) -> AtomId | None:
        """Return the atom assigned to a fixture qualified name."""
        return self.qualnames.get(qual_spec)

    def get_scope_unit(self, scope_id: ScopeId) -> IRScopeUnit:
        """Return the fixture scope, raising KeyError if absent."""
        return self.scope_units[scope_id]

    def get_cfg(self, scope_id: ScopeId) -> ControlFlowGraph:
        """Return the fixture graph, raising KeyError if absent."""
        return self.cfgs[scope_id]

    def all_module_qualnames(self) -> tuple[str, ...]:
        """Return declared and scope-derived module names."""
        modules = set(self.modules)
        modules.update(scope.module_qualname for scope in self.scope_units.values())
        return tuple(sorted(modules))

    def scope_ids_in_project(self) -> tuple[ScopeId, ...]:
        """Return fixture scope identifiers in ascending order."""
        return tuple(sorted(self.scope_units))


@dataclass(slots=True)
class StubTamperIndexView:
    """Configurable tamper snapshot recording every emitted delta."""

    escaped_globals: set[str] = field(default_factory=set)
    dynamic_write_sites: dict[str, tuple[StmtId, ...]] = field(default_factory=dict)
    sys_modules_writes: set[str] = field(default_factory=set)
    pep562_hooks: set[str] = field(default_factory=set)
    epoch: int = 0
    affected_modules: tuple[str, ...] = ()
    deltas: list[tuple[StmtId, bool, bool, tuple[AtomDescriptor, ...]]] = field(
        default_factory=list
    )

    def has_escaped_globals(self, mod_qual: str) -> bool:
        """Return the configured globals escape flag."""
        return mod_qual in self.escaped_globals

    def get_dyn_attr_write_sites(self, mod_qual: str) -> tuple[StmtId, ...]:
        """Return the configured dynamic write sites in ascending order."""
        return tuple(sorted(set(self.dynamic_write_sites.get(mod_qual, ()))))

    def has_sys_modules_write(self, mod_qual: str) -> bool:
        """Return the configured sys.modules write flag."""
        return mod_qual in self.sys_modules_writes

    def has_pep562_hook(self, mod_qual: str) -> bool:
        """Return the configured module hook flag."""
        return mod_qual in self.pep562_hooks

    def current_epoch(self) -> int:
        """Return the current fixture epoch."""
        return self.epoch

    def notify_points_to_delta(
        self,
        stmt_id: StmtId,
        is_dyn_setattr_target: bool,
        is_external_escape_arg: bool,
        newly_reached_atoms: Sequence[AtomDescriptor],
    ) -> tuple[str, ...]:
        """Record the delta and return configured changes once."""
        delta = (stmt_id, is_dyn_setattr_target, is_external_escape_arg, tuple(newly_reached_atoms))
        self.deltas.append(delta)
        affected = tuple(sorted(set(self.affected_modules)))
        if affected:
            self.epoch += 1
            self.affected_modules = ()
        return affected


@dataclass(slots=True)
class StubPointsToGraphView:
    """Fixture-populated slots, producers, and closed caller relations."""

    slot_values: dict[SlotId, ProductLatticeVal] = field(default_factory=dict)
    producers: dict[SlotId, tuple[SlotId, ...]] = field(default_factory=dict)
    callers: dict[ScopeId, tuple[tuple[ScopeId, StmtId], ...]] = field(default_factory=dict)
    closed_scopes: set[ScopeId] = field(default_factory=set)

    def get_slot_val(self, slot: SlotId) -> ProductLatticeVal:
        """Return the fixture value or lattice bottom for an empty slot."""
        value = self.slot_values.get(slot)
        return ProductLatticeVal.bottom() if value is None else value

    def incoming_producers(self, slot: SlotId) -> tuple[SlotId, ...]:
        """Return fixture producers in deterministic order."""
        return tuple(sorted(set(self.producers.get(slot, ()))))

    def callers_of_scope(self, scope_id: ScopeId) -> tuple[tuple[ScopeId, StmtId], ...]:
        """Return fixture call sites in deterministic order."""
        return tuple(sorted(set(self.callers.get(scope_id, ()))))

    def is_all_callers_closed(self, scope_id: ScopeId) -> bool:
        """Return the configured caller coverage flag."""
        return scope_id in self.closed_scopes
