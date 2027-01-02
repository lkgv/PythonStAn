"""Reconstruct role requests from the current program. No predicted edge is trusted."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments
from pythonstan.tcb_core.gates.witness_search_v31 import first, receiver


def norm(s):
    return s.removeprefix("src.").removesuffix(".<module>").replace(":", ".")


class Refused(ValueError):
    """A local refusal, without any authority to withdraw existing values."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def numbers(text):
    pieces = text.split(".")
    require(
        len(pieces) == 4 and all(x.isascii() and x.isdecimal() and len(x) <= 9 for x in pieces),
        "span",
    )
    return tuple(map(int, pieces))


@dataclass(frozen=True, slots=True)
class Request:
    host: str
    position: tuple
    operation: str
    action: str
    owner: str
    target: str
    bridge: str
    producer: str
    home: str
    origin: tuple

    @classmethod
    def decode(cls, q):
        tags = ("op", "act", "class", "target", "bridge", "producer", "home", "at")
        require(len(q.members) == len(tags), "shape")
        parts = []
        for tag, cell in zip(tags, q.members, strict=True):
            prefix, sep, content = cell.partition("=")
            require(prefix == tag and sep and content, "fields")
            parts.append(content)
        return cls(q.scope, numbers(q.subject), *parts[:-1], numbers(parts[-1]))


@dataclass(frozen=True, slots=True)
class Use:
    unit: ir.IRScopeUnit
    stmt: object
    variable: str
    label: str
    params: tuple
    syntax: ast.expr


def use(world, unit, st, op, n):
    if op == "method" and isinstance(st, ir.IRCallStmt) and isinstance(n, ast.Call):
        load = receiver(world, unit, st)
        require(
            load
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == load.attr_name
            and _span(n.func) == _span(load),
            "method",
        )
        args = arguments(st)
        require(args is not None, "unpack")
        return Use(unit, st, load.base_var, load.attr_name, args, n)
    if op in ("read", "write") and isinstance(n, ast.Attribute):
        write = op == "write"
        require(isinstance(st, ir.IRStoreAttr if write else ir.IRLoadAttr), "access")
        require(n.attr == st.attr_name, "label")
        params = ((st.value_var,) if write else (), ())
        return Use(unit, st, st.base_var, st.attr_name, params, n)
    if op == "item" and isinstance(n, ast.Subscript):
        require(isinstance(st, (ir.IRLoadSubscr, ir.IRStoreSubscr)), "index")
        store = isinstance(st, ir.IRStoreSubscr)
        params = (st.index_var, st.value_var) if store else (st.index_var,)
        label = "__setitem__" if store else "__getitem__"
        return Use(unit, st, st.base_var, label, (params, ()), n)
    raise Refused("operation")


class Program:
    """Indexes owned by a single revision. Retain AST and IR object identity."""

    def __init__(self, world):
        self.w = world
        self.names = defaultdict(list)
        self.locations = defaultdict(list)
        self.nodes = defaultdict(list)
        self.stores = defaultdict(list)
        self._modules = set()
        for u in world.units.values():
            self.names[norm(u.qualname)].append(u)
            parent = world.units.get(u.parent_scope_id)
            for st in u.stmts:
                if st.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                self.locations[u.scope_id, _span(st)].append(st)
                if (
                    isinstance(st, ir.IRStoreAttr)
                    and first(u) == st.base_var
                    and parent
                    and parent.qualname in world.classes
                ):
                    self.stores[parent.qualname, st.attr_name].append((u, st))

    def lookup(self, identity):
        rows = self.names.get(identity, ())
        require(len(rows) == 1, "identity")
        u = rows[0]
        require(u.qualname not in self.w.lens.ambiguous, "duplicate")
        return u

    def expression(self, unit, st, kinds):
        mod = unit.module_qualname
        if mod not in self._modules:
            require(mod in self.w.lens.modules, "module")
            for n in ast.walk(self.w.lens.modules[mod]):
                if isinstance(n, ast.expr):
                    self.nodes[mod, _span(n)].append(n)
            self._modules.add(mod)
        rows = [n for n in self.nodes[mod, _span(st)] if isinstance(n, kinds)]
        require(len(rows) == 1, "syntax")
        return rows[0]

    def resolve(self, q):
        u = self.lookup(q.host)
        require(u.kind is ir.ScopeKind.FUNCTION, "host")
        classes = {
            "method": (ir.IRCallStmt, ast.Call),
            "read": (ir.IRLoadAttr, ast.Attribute),
            "write": (ir.IRStoreAttr, ast.Attribute),
            "item": ((ir.IRLoadSubscr, ir.IRStoreSubscr), ast.Subscript),
        }
        require(q.operation in classes, "operation")
        actual, syntax = classes[q.operation]
        rows = [st for st in self.locations[u.scope_id, q.position] if isinstance(st, actual)]
        require(len(rows) == 1, "location")
        st = rows[0]
        return use(self.w, u, st, q.operation, self.expression(u, st, syntax))
