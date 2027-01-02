"""Find named Python inner bodies and deferred generator bodies on their own IR coordinates."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.proof_index_v31 import _span

NESTED = ".<locals>."
_FN = (ast.FunctionDef, ast.AsyncFunctionDef)
_LAYERS = (
    *_FN,
    ast.ClassDef,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)


def permitted(name, allow):
    """Test every ordinary path component. Keep the original identity for all lookups."""
    if type(name) is not str or len(name) > 420 or name.count(NESTED) > 8:
        return False
    pieces = family.norm(name).split(NESTED)
    if pieces[-1] == "<genexpr>":
        pieces.pop()
    if not pieces or not all(family._valid_symbol(part) for part in pieces):
        return False
    return allow(pieces[0]) and allow(".".join(pieces))


def _contents(node):
    if isinstance(node, ast.GeneratorExp):
        todo = list(reversed(list(ast.iter_child_nodes(node))))
    else:
        todo = list(reversed(node.body))
    while todo:
        n = todo.pop()
        yield n
        if not isinstance(n, _LAYERS):
            todo.extend(reversed(list(ast.iter_child_nodes(n))))


def _source_child(node, entry, label):
    for n in _contents(node):
        if not isinstance(n, _LAYERS) or _span(n) != _span(entry):
            continue
        if isinstance(n, _FN) and isinstance(entry, ir.IRFuncDef) and n.name == label:
            yield n
        if isinstance(n, ast.ClassDef) and isinstance(entry, ir.IRClassDef) and n.name == label:
            yield n
        if (
            isinstance(n, ast.GeneratorExp)
            and isinstance(entry, ir.IRCallStmt)
            and label == "<genexpr>"
        ):
            yield n


@dataclass(frozen=True, slots=True)
class Demand:
    host: object
    statement: object
    load: object
    source: object
    kind: str

    @property
    def key(self):
        return family.norm(self.host.qualname), _span(self.statement)

    @property
    def label(self):
        return self.load.attr_name

    @property
    def base(self):
        return self.source.value if self.kind == "getter" else self.source.func.value


class Bodies:
    def __init__(self, world, ev, allow):
        self.world = world
        self.ev = ev
        self.allow = allow
        self.cache = {}
        self.entries = {}

    def get(self, u):
        if u.scope_id not in self.cache:
            self.cache[u.scope_id] = None
            self.cache[u.scope_id] = self._locate(u)
        return self.cache[u.scope_id]

    def _entry(self, u):
        w = self.world
        parent = w.units.get(u.parent_scope_id)
        if (
            not parent
            or parent.module_qualname != u.module_qualname
            or parent.file_path != u.file_path
        ):
            return
        separator = NESTED if parent.kind is ir.ScopeKind.FUNCTION else "."
        label = u.qualname.rpartition(".")[2]
        if u.qualname != parent.qualname + separator + label:
            return
        candidates = []
        for st in parent.stmts:
            if st.stmt_id in parent.compiler_only_dispatch_ids:
                continue
            if isinstance(st, (ir.IRFuncDef, ir.IRClassDef)) and st.child_scope_id == u.scope_id:
                if u.is_comprehension or st.target_var != label:
                    return
                if isinstance(st, ir.IRClassDef) != (u.kind is ir.ScopeKind.CLASS):
                    return
                candidates.append(st)
            if isinstance(st, ir.IRCallStmt) and st.generator_body == u.scope_id:
                if not u.is_comprehension or label != "<genexpr>":
                    return
                candidates.append(st)
        if len(candidates) == 1:
            return parent, candidates[0], label

    def _locate(self, u):
        q = u.qualname
        w = self.world
        if u.eager_call_owner is not None or not permitted(q, self.allow):
            return
        if len(w.keys[q]) != 1 or q in w.lens.ambiguous:
            return
        if NESTED not in q:
            fn = w.lens.defs.get(q)
            if not fn or fn.module != u.module_qualname or u.kind is not ir.ScopeKind.FUNCTION:
                return
            return fn.node
        outcome = self._entry(u)
        if not outcome:
            return
        parent, entry, label = outcome
        node = self.get(parent)
        if node is None:
            return
        sources = tuple(_source_child(node, entry, label))
        if len(sources) != 1:
            return
        self.entries[u.scope_id] = entry
        return sources[0]

    def source_owner(self, u, raw):
        """Return the defining scope only across an intact lexical cell chain."""
        if raw in u.local_vars:
            return u
        tok = dict(u.free_bindings).get(raw)
        if tok is None:
            return
        for _ in range(9):
            u = self.world.units.get(u.parent_scope_id)
            if not u or self.get(u) is None:
                return
            if dict(u.cell_bindings).get(raw) == tok:
                return u
            if dict(u.free_bindings).get(raw) != tok:
                return

    def _callee(self, u, st, expr):
        if not isinstance(expr.func, ast.Attribute) or st.generator_body is not None:
            return
        load = self.world.single(u, st.func_var)
        if not isinstance(load, ir.IRLoadAttr) or load.attr_name != expr.func.attr:
            return
        if _span(load) != _span(expr.func) or load.stmt_id in u.compiler_only_dispatch_ids:
            return
        if isinstance(expr.func.value, ast.Name) and load.base_var != expr.func.value.id:
            return
        return Demand(u, st, load, expr, "method")

    def demands(self, u, node):
        calls = defaultdict(list)
        access = defaultdict(list)
        called = set()
        for n in _contents(node):
            if isinstance(n, ast.Call):
                calls[_span(n)].append(n)
                called.add(n.func)
            elif isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load):
                access[_span(n)].append(n)
        for st in u.stmts:
            if st.stmt_id in u.compiler_only_dispatch_ids or st.stmt_id in self.ev.closed:
                continue
            if isinstance(st, ir.IRCallStmt):
                found = calls.get(_span(st), ())
                if len(found) == 1 and (d := self._callee(u, st, found[0])):
                    yield d
            if isinstance(st, ir.IRLoadAttr):
                found = access.get(_span(st), ())
                if len(found) != 1 or found[0] in called or found[0].attr != st.attr_name:
                    continue
                if isinstance(found[0].value, ast.Name) and found[0].value.id != st.base_var:
                    continue
                yield Demand(u, st, st, found[0], "getter")
