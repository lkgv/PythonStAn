"""Conservative lexical joins for tracking possible namespace replacements.

A delayed driver or callback can observe any of the bindings of a captured
name. Straight-line execution still replaces a local value. Exceptional and
loop constructs retain the earlier binding as well. Only the effect index
uses these sets. They are never evidence for a positive call.
"""

from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.tcb_core.gates.recent_object_v31 import require


def arms(n):
    if isinstance(n.test, ast.Constant):
        return (n.body if n.test.value else n.orelse,)
    return n.body, n.orelse


def combine(left, right, absent):
    return {k: left.get(k, absent(k)) | right.get(k, absent(k)) for k in left.keys() | right.keys()}


def _unknown(key):
    return {None}


class LexicalEffects(ast.NodeVisitor):
    """Delay function bodies until the enclosing lexical frame has been scanned."""

    def __init__(self, unbound):
        self.unbound = unbound
        self.weak = False
        self.depth = 0
        self.discarded = set()

    def _bind(self, key, refs, text):
        if self.weak:
            refs = refs | self.names.get(key, self.unbound(key))
            text = text | self.strings.get(key, {None})
        self.names[key], self.strings[key] = refs, text
        self.all_names[key].update(refs)
        self.all_strings[key].update(text)
        # Refuse this proof family instead of truncating sets of alternatives.
        require(len(self.all_names[key]) <= 1024 and len(self.all_strings[key]) <= 1024)

    def _scan(self, body):
        before = self.weak
        self.weak = False
        self.pending = []
        # Do not mutate a caller's set while scanning a deferred scope.
        self.all_names = defaultdict(set, {k: set(v) for k, v in self.names.items()})
        self.all_strings = defaultdict(set, {k: set(v) for k, v in self.strings.items()})
        for node in body:
            self.visit(node)
        self.weak = before
        pending = self.pending
        if pending:
            captured = dict(self.all_names), dict(self.all_strings)
            for owner, unit in pending:
                self._deferred(owner, unit, captured)

    def _deferred(self, owner, unit, captured):
        previous = self.names, self.strings, self.owner
        self.names, self.strings, self.owner = captured[0].copy(), captured[1].copy(), owner
        self.depth += 1
        a = unit.args
        for param in (*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg):
            if param:
                self.names[param.arg] = {"?" + self.owner + "." + param.arg}
                self.strings.pop(param.arg, None)
        self._scan([unit.body] if isinstance(unit, ast.Lambda) else unit.body)
        self.depth -= 1
        self.names, self.strings, self.owner = previous

    def visit_FunctionDef(self, node):
        for decorator in node.decorator_list:
            self.active.update(self._refs(decorator))
            self.visit(decorator)
        self.visit(node.args)
        if node.returns:
            self.visit(node.returns)
        self.pending.append((self.owner, node))

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self.visit(node.args)
        self.pending.append((self.owner, node))

    def visit_ClassDef(self, node):
        for decorator in node.decorator_list:
            self.active.update(self._refs(decorator))
            self.visit(decorator)
        for item in (*node.bases, *node.keywords):
            self.visit(item)
        self.depth += 1
        env = self.names, self.strings, self.owner, self.all_names, self.all_strings
        self.names, self.strings, self.owner = (
            self.names.copy(),
            self.strings.copy(),
            self.owner + "." + node.name,
        )
        self.all_names, self.all_strings = defaultdict(set), defaultdict(set)
        for stmt in node.body:
            self.visit(stmt)
        self.names, self.strings, self.owner, self.all_names, self.all_strings = env
        self.depth -= 1

    def visit_Import(self, node):
        for sym in node.names:
            base = sym.name.partition(".")[0]
            self._bind(sym.asname or base, {sym.name if sym.asname else base}, {None})

    def visit_ImportFrom(self, node):
        if not node.level and node.module:
            for sym in node.names:
                self._bind(sym.asname or sym.name, {node.module + "." + sym.name}, {None})

    def visit_If(self, node):
        self.visit(node.test)
        names, strings = self.names, self.strings
        out = []
        for suite in arms(node):
            self.names, self.strings = names.copy(), strings.copy()
            for stmt in suite:
                self.visit(stmt)
            out.append((self.names, self.strings))
        if len(out) == 2:
            (a, b), (c, d) = out
            self.names = combine(a, c, self.unbound)
            self.strings = combine(b, d, _unknown)

    def _possible(self, node):
        previous = self.weak
        self.weak = True
        self.generic_visit(node)
        self.weak = previous

    visit_For = visit_AsyncFor = visit_While = visit_Try = visit_TryStar = visit_Match = _possible
    visit_With = visit_AsyncWith = visit_comprehension = _possible

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.active.update(p for p in self.names.get(node.id, ()) if p.startswith("#"))
        elif isinstance(node.ctx, ast.Store) and self.weak:
            self._bind(node.id, self.unbound(node.id), {None})

    def visit_Expr(self, node):
        if isinstance(node.value, ast.Call):
            self.discarded.add(node.value)
        self.generic_visit(node)

    def visit_Assign(self, node):
        if all(isinstance(t, ast.Name) for t in node.targets):
            self.discarded.add(node.value)
        self.generic_visit(node)
        for target in node.targets:
            self._assign(target, node.value)

    def visit_NamedExpr(self, node):
        self.generic_visit(node)
        self._assign(node.target, node.value)

    def visit_AnnAssign(self, node):
        if node.value and isinstance(node.target, ast.Name):
            self.discarded.add(node.value)
        self.generic_visit(node)
        if node.value:
            self._assign(node.target, node.value)
