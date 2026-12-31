"""Recover a source owner without changing physical call identity or lexical bindings."""
from __future__ import annotations

from collections.abc import Mapping

from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core import ir_nodes as ir


def source_host(unit: ir.IRScopeUnit, units: Mapping[ScopeId, ir.IRScopeUnit]) -> ir.IRScopeUnit:
    """Only compiler-created comprehension scopes may cross a lexical boundary."""
    cur = unit
    seen = set()
    while cur.is_comprehension:
        if cur.scope_id in seen or cur.parent_scope_id is None:
            return unit
        seen.add(cur.scope_id)
        parent = units.get(cur.parent_scope_id)
        if parent is None or parent.file_path != cur.file_path or parent.module_qualname != cur.module_qualname:
            return unit
        cur = parent
    return cur


def lexical_calls(units: Mapping[ScopeId, ir.IRScopeUnit]):
    """Require the caller to match all four span coordinates and reject ambiguities."""
    for unit in units.values():
        host = source_host(unit, units)
        for call in unit.stmts:
            if isinstance(call, ir.IRCallStmt) and call.stmt_id not in unit.compiler_only_dispatch_ids:
                yield host, unit, call
