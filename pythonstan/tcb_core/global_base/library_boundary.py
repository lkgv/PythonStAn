"""Unobserved callers may pass unknown arguments to nameable library functions."""
from __future__ import annotations

from collections.abc import Mapping

from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.constraints_entries import _entry_site
from pythonstan.tcb_core.lattice.intern_table import OpenPortKind


def exposure(units: Mapping[ScopeId, ir.IRScopeUnit], scope: ir.IRScopeUnit) -> tuple[str, ...]:
    """Reject nested function-local definitions and uncertain lexical chains."""
    chain = [scope.qualname.rsplit(".", 1)[-1]]
    parent = scope.parent_scope_id
    seen = set()
    while parent is not None and parent in units and parent not in seen:
        seen.add(parent)
        owner = units[parent]
        if owner.kind is ir.ScopeKind.MODULE:
            return tuple(reversed(chain)) if all(n.isidentifier() for n in chain) else ()
        if owner.kind is not ir.ScopeKind.CLASS:
            break
        chain.append(owner.qualname.rsplit(".", 1)[-1])
        parent = owner.parent_scope_id
    return ()


def addressable(units, enabled: bool) -> frozenset[ScopeId]:
    if not enabled:
        return frozenset()
    return frozenset(uid for uid, u in units.items()
                     if u.kind is ir.ScopeKind.FUNCTION and exposure(units, u))


def supply(s) -> None:
    """No receiver, function identity, or ordinary caller is invented by this rule."""
    if not s.open_library_scopes:
        return
    frames = s._frames
    frames.external = s.open_library_scopes.intersection(frames.scopes)
    frames.active.update(frames.external)
    for uid in sorted(s.open_library_scopes):
        unit = s._scopes[uid]
        if unit.param_sig is None:
            continue
        # Ordinary unresolved parameters may be discharged by local caller enumeration.
        # Enumerating a compilation cannot discharge a caller outside that compilation.
        outside = s._open(_entry_site(uid), OpenPortKind.EXTERNAL_CALLER)
        for name in s._parameters(unit.param_sig):
            slot = s._variable(unit, name)
            s.add_base_fact(frames.version(slot, 1), outside)
