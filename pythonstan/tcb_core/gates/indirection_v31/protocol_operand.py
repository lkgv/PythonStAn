"""Signed local routes to an operand of an implicit Python operation.

Each route identifies the IR operand and a specific parameter or producer.
A possible class at that boundary remains a hypothesis. A clean synthetic
parameter or an unproved register never supplies an authoritative instance.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies
from pythonstan.tcb_core.gates.witness_table_v31 import var


@dataclass(frozen=True, slots=True)
class Root:
    kind: str
    label: str
    origin: int
    steps: tuple
    uses: tuple
    direct: str | None = None


def label(x):
    return x if x and x.isidentifier() else ""


def _parameters(u):
    sig = u.param_sig
    return () if not sig else (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)


def _decl(parent, u):
    seq = [
        s
        for s in parent.stmts
        if isinstance(s, ir.IRFuncDef)
        and s.child_scope_id == u.scope_id
        and s.stmt_id not in parent.compiler_only_dispatch_ids
    ]
    require(len(seq) == 1, "function")
    return seq[0]


class Roots:
    def __init__(self, w, chain):
        self.w = w
        self.chain = chain
        self.bodies = Bodies(w, None, family._public)
        self.pos = defaultdict(list)
        self.headers = {}
        self.modules = set()
        self.cache = {}

    def expression(self, u, st, ty):
        mod = u.module_qualname
        if mod not in self.modules:
            self.modules.add(mod)
            for n in ast.walk(self.w.lens.modules[mod]):
                if hasattr(n, "lineno") and hasattr(n, "end_lineno"):
                    self.pos[mod, _span(n)].append(n)
        matches = [n for n in self.pos[mod, _span(st)] if isinstance(n, ty)]
        if len(matches) == 1:
            return matches[0]

    def header(self, u):
        if u.scope_id not in self.headers:
            x = family._host(self.w, u)
            self.headers[u.scope_id] = x[:2] if x else None
        return self.headers[u.scope_id]

    def inspect(self, u, raw, before):
        ident = (u.scope_id, raw, before.stmt_id)
        if ident not in self.cache:
            try:
                self.cache[ident] = self._walk(u, raw, before)
            except Refused:
                self.cache[ident] = None
        return self.cache[ident]

    def _loop_target(self, u, raw, rows, before):
        # The active for binding overwrites any earlier loop of the same name.
        # A copy from another branch or an assignment inside this loop is not interchangeable.
        require(before is not None and raw.isidentifier(), "ambiguous_origin")
        viable = []
        for row in rows:
            if not isinstance(row, ir.IRCopyVar) or not precedes(u, row, before):
                continue
            op = self.w.single(u, row.source)
            if not isinstance(op, ops.IRUnaryOp) or op.op.name != "ITER_NEXT":
                continue
            node = self.expression(u, op, ast.For)
            if (
                node is None
                or not isinstance(node.target, ast.Name)
                or node.target.id != raw
                or _span(node.target) != _span(row)
            ):
                continue
            where = _span(before)
            if not any(
                _span(stmt)[:2] <= where[:2] and where[2:] <= _span(stmt)[2:] for stmt in node.body
            ):
                continue
            if any(
                isinstance(n, ast.Name) and n.id == raw and isinstance(n.ctx, (ast.Store, ast.Del))
                for stmt in node.body
                for n in ast.walk(stmt)
            ):
                continue
            viable.append(row)
        require(len(viable) == 1, "ambiguous_origin")
        return viable[0]

    def _result(self, u, st):
        call = self.expression(u, st, ast.Call)
        require(call and not st.generator_body and not st.subscript_delete, "call")
        name = call.func
        role = (
            name.id
            if isinstance(name, ast.Name)
            else name.attr
            if isinstance(name, ast.Attribute)
            else None
        )
        require(role, "call_label")
        if isinstance(name, ast.Name):
            require(name.id == st.func_var, "callee")
            require(
                role
                not in (
                    "bool",
                    "int",
                    "str",
                    "dict",
                    "list",
                    "set",
                    "tuple",
                    "float",
                    "bytes",
                    "range",
                    "isinstance",
                    "getattr",
                    "hasattr",
                    "iter",
                    "type",
                    "id",
                    "print",
                    "super",
                    "hash",
                    "len",
                    "issubclass",
                    "sorted",
                    "reversed",
                    "all",
                    "any",
                    "abs",
                    "repr",
                    "open",
                    "zip",
                    "map",
                    "filter",
                    "enumerate",
                ),
                "builtin",
            )
        elif isinstance(name, ast.Attribute):
            target = self.w.single(u, st.func_var)
            require(
                isinstance(target, ir.IRLoadAttr)
                and target.attr_name == role
                and _span(target) == _span(name)
                and precedes(u, target, st),
                "method",
            )
        cls = self.chain.expanded(u.module_qualname, name)
        return role, cls

    def _walk(self, u, raw, before):
        steps = []
        uses = []
        first = label(raw)

        def end(kind, role, st, direct=None):
            steps.append((kind, st.stmt_id, role))
            return Root(kind, role, st.stmt_id, tuple(reversed(steps)), tuple(uses), direct)

        for _ in range(7):
            uses.append(var(u.scope_id, raw))
            rows = self.w.binding.get((u.scope_id, raw), ())
            if not rows:
                if raw in _parameters(u):
                    parent = self.w.units[u.parent_scope_id]
                    decl = _decl(parent, u)
                    header = self.header(u)
                    if header and header[0] == raw:
                        return end("first", raw, decl, header[1])
                    if parent.kind is ir.ScopeKind.CLASS and family._first(u) == raw:
                        raise Refused("owner")
                    return end("formal", raw, decl)
                owner = self.bodies.source_owner(u, raw)
                require(owner is not None and owner is not u and raw in u.free_vars, "unbound")
                entry = self.bodies.entries.get(u.scope_id)
                require(entry, "capture")
                steps.append(("capture", entry.stmt_id, raw))
                u, before = owner, None
                continue
            st = rows[0] if len(rows) == 1 else self._loop_target(u, raw, rows, before)
            require(st.stmt_id not in u.compiler_only_dispatch_ids, "compiler")
            require(before is None or precedes(u, st, before), "ordering")
            if isinstance(st, ir.IRCopyVar):
                steps.append(("operand_copy", st.stmt_id, label(st.source) or first))
                before, raw = st, st.source
                first = first or label(raw)
                continue
            if isinstance(st, ir.IRLoadAttr):
                node = self.expression(u, st, ast.Attribute)
                require(
                    node and node.attr == st.attr_name and isinstance(node.ctx, ast.Load),
                    "attribute",
                )
                return end("field", st.attr_name, st)
            if isinstance(st, ir.IRCallStmt):
                role, cls = self._result(u, st)
                return end("result", role, st, cls)
            if isinstance(st, ir.IRLoadSubscr):
                require(self.expression(u, st, ast.Subscript), "subscript")
                base = self.w.single(u, st.base_var)
                role = label(st.base_var) or (
                    base.attr_name if isinstance(base, ir.IRLoadAttr) else first
                )
                return end("item", role, st)
            if isinstance(st, ops.IRUnaryOp) and st.op.name == "ITER_NEXT":
                init = self.w.single(u, st.operand_var)
                require(isinstance(init, ops.IRUnaryOp) and init.op.name == "ITER_INIT", "iterator")
                require(not st.is_async_iteration and not init.is_async_iteration, "async")
                require(precedes(u, init, st), "iterator_order")
                source = self.w.single(u, init.operand_var)
                role = label(init.operand_var) or (
                    source.attr_name if isinstance(source, ir.IRLoadAttr) else first
                )
                steps.append(("element", st.stmt_id, first))
                return end("iteration", role, init)
            raise Refused("container_or_computed")
        raise Refused("depth")
