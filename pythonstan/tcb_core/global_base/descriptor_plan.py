"""Bind ordinary and builtin Python descriptors from unambiguous native declarations.

Read the lowered decorator operand and its actual application together. A project
decorator called 'staticmethod' is not the builtin. An unresolved decorated member
does not inherit the plain instance-method calling convention.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core import ir_nodes as ir

_BUILTINS: Final = frozenset({"property", "staticmethod", "classmethod"})
_IMPLICIT_CLASS: Final = frozenset({"__class_getitem__", "__init_subclass__"})
_Writes = dict[str, list[ir.IRStmt]]


@dataclass(frozen=True, slots=True)
class Member:
    target: ir.IRScopeUnit
    binding: str
    owner: str

    def implicit_receiver(self, on_class: bool) -> bool:
        if self.binding == "staticmethod":
            return False
        return self.binding == "classmethod" or not on_class


def _written(scope: ir.IRScopeUnit) -> _Writes:
    out: _Writes = defaultdict(list)
    for s in scope.stmts:
        for key in ir.stmt_write_vars(s):
            out[key].append(s)
    return out


def _masked(scope: ir.IRScopeUnit) -> frozenset[str]:
    if any(isinstance(s, ir.IRImportStmt) and s.imported_symbol == "*" for s in scope.stmts):
        return _BUILTINS
    return _BUILTINS.intersection(scope.local_vars | scope.free_vars | _written(scope).keys())


def _builtin(raw: str, writes: _Writes, masked: frozenset[str]) -> str | None:
    seen: set[str] = set()
    while raw not in seen:
        if raw in _BUILTINS:
            return None if raw in masked else raw
        seen.add(raw)
        match writes.get(raw):
            case [ir.IRCopyVar(source=source, may_read_unbound=False)]:
                raw = source
            case _:
                break
    return None


def _binding(node: ir.IRFuncDef, writes: _Writes, masked: frozenset[str]) -> str:
    key = node.target_var
    if not node.decorator_vars:
        if key in _IMPLICIT_CLASS:
            return "classmethod"
        return "staticmethod" if key == "__new__" else "method"
    match node.decorator_vars, writes.get(key):
        case (decorator,), [ir.IRFuncDef(), ir.IRCallStmt() as use] if (
            use.func_var == decorator and not use.kw_args and use.pos_args == ((key, False),)
        ):
            return _builtin(decorator, writes, masked) or "unknown"
    return "unknown"


def _aliases(owner: ir.IRScopeUnit, by_id: Mapping[ScopeId, ir.IRScopeUnit],
             masked: frozenset[str]) -> tuple[dict[str, Member], set[str]]:
    writes = _written(owner)
    methods: dict[str, Member] = {}
    for stmt in owner.stmts:
        if isinstance(stmt, ir.IRFuncDef) and stmt.child_scope_id in by_id:
            key = stmt.target_var
            kind = _binding(stmt, writes, masked)
            if len(writes[key]) != 1 + len(stmt.decorator_vars):
                kind = "unknown"
            methods[key] = Member(by_id[stmt.child_scope_id], kind, owner.qualname)
        if isinstance(stmt, ir.IRCopyVar) and not stmt.may_read_unbound:
            if stmt.source in methods and len(writes[stmt.target]) == 1:
                methods[stmt.target] = methods[stmt.source]
    return methods, set(writes)


def _conditional_choices(owner: ir.IRScopeUnit, by_id: Mapping[ScopeId, ir.IRScopeUnit]):
    """Possible plain methods in a conditional class suite, never an exclusive binding."""
    if not any(isinstance(st, ir.IRJumpCond) for st in owner.stmts):
        return {}
    result = {}
    for key, writers in _written(owner).items():
        if len(writers) < 2 or key in (*_IMPLICIT_CLASS, "__new__"):
            continue
        members = [
            Member(by_id[w.child_scope_id], "method", owner.qualname)
            for w in writers if isinstance(w, ir.IRFuncDef) and not w.decorator_vars
            and w.child_scope_id in by_id and w.target_var == key
        ]
        if len(members) == len(writers):
            result[key] = tuple(members)
    return result


def _alias_targets(members: dict[str, Member]) -> dict[str, str]:
    return {
        name: member.target.qualname for name, member in members.items()
        if name != member.target.qualname.rsplit(".", 1)[-1]
        and member.binding in ("method", "staticmethod", "classmethod")
    }


class DescriptorIndex:
    """Per-session immutable declaration facts. No live receivers are cached."""

    def __init__(self, by_id: Mapping[ScopeId, ir.IRScopeUnit]) -> None:
        modules = {u.module_qualname: _masked(u) for u in by_id.values()
                   if u.kind is ir.ScopeKind.MODULE}
        self.methods: dict[str, dict[str, Member]] = {}
        self.alternatives: dict[str, dict[str, tuple[Member, ...]]] = {}
        self.aliases: dict[str, dict[str, str]] = {}
        self.writes: dict[str, set[str]] = {}
        self.functions: dict[ScopeId, Member] = {}
        self.inherited: set[str] = set()
        self.hooks: set[str] = set()
        self.labels: set[str] = set()
        for unit in by_id.values():
            for node in unit.stmts:
                if isinstance(node, ir.IRClassDef) and node.base_vars and node.child_scope_id in by_id:
                    self.inherited.add(by_id[node.child_scope_id].qualname)
            if unit.kind is not ir.ScopeKind.CLASS:
                continue
            masked = _masked(unit) | modules.get(unit.module_qualname, _BUILTINS)
            members, writes = _aliases(unit, by_id, masked)
            self.methods[unit.qualname] = members
            if choices := _conditional_choices(unit, by_id):
                self.alternatives[unit.qualname] = choices
            self.aliases[unit.qualname] = _alias_targets(members)
            self.writes[unit.qualname] = writes
            for m in members.values():
                self.functions[m.target.scope_id] = m
            self.hooks.update(members)
            self.labels.update(writes)

    def direct(self, owner: str, name: str) -> Member | None:
        return self.methods.get(owner, {}).get(name)

    def may_inherit(self, owner: str, name: str) -> bool:
        return name in self.hooks and owner in self.inherited and name not in self.writes[owner]
