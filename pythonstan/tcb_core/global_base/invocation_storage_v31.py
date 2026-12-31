"""Native, statement-indexed call targets conditional on one fresh invocation.

The result belongs to a particular input digest and solver revision. No proof
from a previous result can be installed into a session or a general call graph.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Generic, TypeVar

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.protocols import RawCallEdgeDTO

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True, order=True)
class Definition:
    module: str
    name: str
    line: int
    column: int


@dataclass(frozen=True, slots=True, order=True)
class Step:
    host: Definition
    start: tuple[int, int]
    end: tuple[int, int]
    operation: str
    target: Definition


@dataclass(frozen=True, slots=True)
class SupportedCall:
    statement: StmtId
    host: ScopeId
    target: ScopeId
    operation: str
    edge: RawCallEdgeDTO


@dataclass(frozen=True, slots=True)
class InvocationStorage(Generic[_T]):
    certificate: _T | None
    revision: object
    facts: tuple[SupportedCall, ...]
    reason: str | None

    def call_edges_by_statement(self) -> tuple[tuple[StmtId, RawCallEdgeDTO], ...]:
        return tuple((fact.statement, fact.edge) for fact in self.facts)


def _operation(stmt):
    if isinstance(stmt, ir.IRCallStmt):
        return "call"
    if isinstance(stmt, ir.IRStoreAttr):
        return "store"
    if isinstance(stmt, ir.IRLoadAttr):
        return "load"
    if isinstance(stmt, ir.IRLoadSubscr):
        return "subscript"
    if isinstance(stmt, ops.IRBinOp) and stmt.op in (ops.BinOpKind.IN, ops.BinOpKind.NOT_IN):
        return "membership"
    return None


def _unique(seq):
    if len(seq) != 1:
        raise ValueError("missing or ambiguous instruction")
    return seq[0]


def _indices(s):
    defs, sites = defaultdict(list), defaultdict(list)
    for u in s._scopes.values():
        for stmt in u.stmts:
            span = stmt.span
            if isinstance(stmt, ir.IRFuncDef):
                fn = s._scopes[stmt.child_scope_id]
                if fn.kind is ir.ScopeKind.FUNCTION and fn.parent_scope_id == u.scope_id:
                    key = Definition(fn.module_qualname, fn.qualname, span.start_line, span.start_col)
                    defs[key].append(fn)
            if kind := _operation(stmt):
                start = span.start_line, span.start_col
                end = span.end_line, span.end_col
                sites[u.scope_id, start, end, kind].append(stmt.stmt_id)
    return defs, sites


def locate(s, entry: Definition, positions: tuple[Step, ...]) -> tuple[SupportedCall, ...]:
    defs, sites = _indices(s)
    root = _unique(defs[entry])
    if s._scopes[root.parent_scope_id].kind is not ir.ScopeKind.MODULE:
        raise ValueError("non-module entry")
    result = []
    for p in positions:
        host, target = _unique(defs[p.host]), _unique(defs[p.target])
        sid = _unique(sites[host.scope_id, p.start, p.end, p.operation])
        if s._statement_scopes.get(sid) != host.scope_id:
            raise ValueError("foreign statement")
        edge = RawCallEdgeDTO(host.module_qualname, host.qualname, p.start[0], target.qualname, "Exact")
        result.append(SupportedCall(sid, host.scope_id, target.scope_id, p.operation, edge))
    return tuple(result)
