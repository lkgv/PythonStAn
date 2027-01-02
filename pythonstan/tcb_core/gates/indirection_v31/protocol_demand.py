"""Source-supported implicit operations and their untrusted receiver hypotheses.

An ordinary operation and a distinct side effect may have the same span.
Keep the operand, operation, defining scope, argument shape and provenance
separate until the final per-site event has passed independent validation.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import witness_protocol_v31 as proto
from pythonstan.tcb_core.gates.indirection_v31.protocol_mapping import Dictionaries
from pythonstan.tcb_core.gates.indirection_v31.protocol_operand import Roots

# Operations available through a user-defined protocol with a fixed call shape.
# Injection through __getattribute__ or a named ordinary method is a different
# proof with different premises.
METHODS = frozenset(
    {
        "__bool__",
        "__len__",
        "__call__",
        "__getitem__",
        "__contains__",
        "__iter__",
        "__reversed__",
        "__repr__",
        "__str__",
        "__hash__",
        "__bytes__",
        "__int__",
        "__float__",
        "__lt__",
        "__gt__",
        "__le__",
        "__ge__",
        "__eq__",
        "__ne__",
        "__or__",
        "__ror__",
        "__ior__",
        "__and__",
        "__rand__",
        "__iand__",
        "__sub__",
        "__rsub__",
        "__add__",
        "__radd__",
        "__mul__",
        "__rmul__",
    }
)
COMPARISON = frozenset(("__lt__", "__gt__", "__le__", "__ge__", "__eq__", "__ne__"))


@dataclass(frozen=True, slots=True)
class Need:
    owner: object
    op: proto.Demand
    root: object
    container: object = None

    @property
    def evidence(self):
        return (self.container.steps if self.container else ()) + self.root.steps

    @property
    def action(self):
        return self.op.role + "_" + self.op.name.strip("_")


def _source(roots, u, d):
    st = d.stmt
    if isinstance(st, ir.IRCallStmt):
        node = roots.expression(u, st, ast.Call)
        if not node:
            return False
        if d.role == "builtin":
            return (
                isinstance(node.func, ast.Name)
                and node.func.id == st.func_var
                and len(node.args) == 1
                and not node.keywords
                and not isinstance(node.args[0], ast.Starred)
            )
        if d.role == "callable":
            # Never reinterpret a direct ordinary method read as an instance.
            return isinstance(node.func, (ast.Name, ast.Call, ast.Subscript))
        return False
    if isinstance(st, ops.IRBinOp):
        kind = ast.Compare if d.name in COMPARISON or d.role == "contains" else ast.BinOp
        node = roots.expression(u, st, kind)
        return node is not None and (not isinstance(node, ast.Compare) or len(node.ops) == 1)
    if isinstance(st, ops.IRAugAssign):
        return roots.expression(u, st, ast.AugAssign) is not None
    if isinstance(st, ir.IRLoadSubscr):
        node = roots.expression(u, st, ast.Subscript)
        return node is not None and isinstance(node.ctx, ast.Load)
    if isinstance(st, ir.IRJumpCond):
        return (
            roots.expression(
                u, st, (ast.If, ast.While, ast.IfExp, ast.BoolOp, ast.Assert, ast.comprehension)
            )
            is not None
        )
    if isinstance(st, ops.IRUnaryOp):
        if d.role != "unary" or st.is_async_iteration:
            return False
        wanted = ast.UnaryOp if st.op.name == "NOT" else ast.expr
        return roots.expression(u, st, wanted) is not None
    return False


def _plain(roots, u, st):
    for d in proto.demands(roots.w, u, st):
        if d.name not in METHODS or not _source(roots, u, d):
            continue
        operand = roots.inspect(u, d.raw, st)
        if not operand:
            continue
        yield Need(u, d, operand)
        if d.name == "__ne__":
            # object.__ne__ delegates to __eq__ unless a class overrides it.
            yield Need(
                u,
                proto.Demand(st, d.raw, d.role + "_negate", "__eq__", d.params, "__ne__"),
                operand,
            )


def _key(dictionaries, u, st):
    data = dictionaries(u, st)
    if data is None:
        return
    raw, container = data
    operand = dictionaries.roots.inspect(u, raw, st)
    if not operand:
        return
    yield Need(u, proto.Demand(st, raw, "key", "__hash__", ((), ())), operand, container)
    yield Need(u, proto.Demand(st, raw, "collision", "__eq__", ((raw,), ())), operand, container)


def demands(w, chain, count, focus=None):
    roots = Roots(w, chain)
    dictionaries = Dictionaries(roots)
    for u in w.units.values():
        if u.kind is not ir.ScopeKind.FUNCTION or u.module_qualname in w.tainted:
            continue
        for st in u.stmts:
            if focus is not None and st.stmt_id not in focus:
                continue
            if st.stmt_id in u.compiler_only_dispatch_ids or roots.bodies.get(u) is None:
                continue
            count["statements"] += 1
            yield from _plain(roots, u, st)
            if isinstance(st, (ir.IRLoadSubscr, ir.IRStoreSubscr, ops.IRBinOp, ir.IRCallStmt)):
                yield from _key(dictionaries, u, st)
