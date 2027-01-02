"""Identify live property builders by declaration order and statement identity.

This catalogue has no Exact authority. It resolves ordinary unshadowed
property(fget, fset) and @property chains, including a prior None placeholder.
A getter and setter may have the same spelling and different scope identities.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_world_v31 import Member


@dataclass(frozen=True, slots=True)
class Accessor:
    owner: str
    name: str
    action: str
    target: ir.IRScopeUnit
    definition: int
    factory: int
    steps: tuple[int, ...]
    form: str

    @property
    def member(self):
        return Member(self.target, "property", True)


def _bare_name(n, key):
    return isinstance(n, ast.Name) and n.id == key


def _shadow(w, unit, cls):
    mod = w.units.get(unit.parent_scope_id)
    if mod is None or mod.kind is not ir.ScopeKind.MODULE:
        return True
    if w.binding.get((mod.scope_id, "property")) or w.binding.get((unit.scope_id, "property")):
        return True
    # Imports and explicit deletes are relevant even if they produce no IR slot.
    for top in (w.lens.modules[unit.module_qualname], cls):
        todo = list(top.body)
        while todo:
            n = todo.pop()
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if n.name == "property":
                    return True
                continue
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                if any((a.asname or a.name.split(".")[0]) in ("property", "*") for a in n.names):
                    return True
            if _bare_name(n, "property") and not isinstance(n.ctx, ast.Load):
                return True
            if isinstance(n, ast.Call) and _bare_name(n.func, "exec"):
                return True
            todo.extend(ast.iter_child_nodes(n))
    return False


def _decl(w, cls, site, node):
    require(
        isinstance(site, ir.IRFuncDef)
        and site.target_var == node.name
        and _span(site) == _span(node)
        and not site.is_async
        and not site.is_generator,
        "function",
    )
    target = w.units.get(site.child_scope_id)
    require(
        target
        and target.parent_scope_id == cls.scope_id
        and target.param_sig
        and target.qualname == cls.qualname + "." + node.name
        and site in cls.stmts,
        "code-owner",
    )
    return target


def precedes(unit, first, second):
    """Compare IR linearization inside a single scope.

    Statement numbers are identities. Lowering subscript or attribute
    assignment can allocate a store ID before walking the target base.
    This is an ordering check for a possible flow, never a dominance proof.
    """
    found = False
    for st in unit.stmts:
        if st is second:
            return found
        if st is first:
            found = True
    return False


def _only_target(n, label):
    if isinstance(n, ast.Assign):
        return len(n.targets) == 1 and _bare_name(n.targets[0], label)
    return isinstance(n, ast.AnnAssign) and _bare_name(n.target, label) and n.value is not None


def _valid_calls(w, cls, call, node):
    require(
        isinstance(call, ir.IRCallStmt)
        and call.func_var == "property"
        and _span(call) == _span(node)
        and node.args
        and len(node.args) <= 2
        and not node.keywords,
        "builder",
    )
    require(all(isinstance(x, ast.Name) for x in node.args), "indirect-argument")
    require(
        call.pos_args == tuple((arg.id, False) for arg in node.args) and not call.kw_args,
        "builder-shape",
    )
    rows = []
    for action, arg in zip(("read", "write"), node.args):
        marks = w.binding.get((cls.scope_id, arg.id), ())
        require(
            len(marks) == 1
            and isinstance(marks[0], ir.IRFuncDef)
            and precedes(cls, marks[0], call)
            and not marks[0].decorator_vars,
            "alias",
        )
        decl = [
            f
            for f in w.lens.classes[cls.qualname].body
            if isinstance(f, ast.FunctionDef) and f.name == arg.id
        ]
        require(
            len(decl) == 1 and not decl[0].decorator_list and decl[0].end_lineno <= node.lineno,
            "local-definition",
        )
        target = _decl(w, cls, marks[0], decl[0])
        rows.append((action, target, marks[0], call))
    return rows


def _decorated(w, unit, nodes, writes):
    require(len(writes) == 2 * len(nodes) and 1 <= len(nodes) <= 2, "decorator-chain")
    rows = []
    for i, n in enumerate(nodes):
        require(isinstance(n, ast.FunctionDef) and len(n.decorator_list) == 1, "decorator")
        f, call = writes[2 * i : 2 * i + 2]
        target = _decl(w, unit, f, n)
        d = n.decorator_list[0]
        require(
            isinstance(call, ir.IRCallStmt)
            and precedes(unit, f, call)
            and _span(call) == _span(d)
            and (call.func_var,) == f.decorator_vars
            and call.pos_args == ((n.name, False),)
            and not call.kw_args
            and call.target == n.name,
            "decorator-link",
        )
        if i == 0:
            require(_bare_name(d, "property"), "decorator-name")
            if call.func_var != "property":
                copy = w.single(unit, call.func_var)
                require(
                    isinstance(copy, ir.IRCopyVar)
                    and copy.source == "property"
                    and not copy.may_read_unbound
                    and _span(copy) == _span(d)
                    and precedes(unit, copy, f),
                    "decorator-copy",
                )
        else:
            require(
                isinstance(d, ast.Attribute) and d.attr == "setter" and _bare_name(d.value, n.name),
                "setter",
            )
            load = w.single(unit, call.func_var)
            require(
                isinstance(load, ir.IRLoadAttr)
                and _span(load) == _span(d)
                and load.attr_name == "setter"
                and load.base_var == n.name
                and precedes(unit, writes[1], load)
                and precedes(unit, load, f),
                "setter-predecessor",
            )
        rows.append(("write" if i else "read", target, f, call))
    return rows


def walk(w, cls, unit, label):
    nodes = [
        n
        for n in cls.body
        if (isinstance(n, ast.FunctionDef) and n.name == label) or _only_target(n, label)
    ]
    writes = tuple(w.binding.get((unit.scope_id, label), ()))
    require(nodes and writes, "class-slot")
    require(all(precedes(unit, a, b) for a, b in zip(writes, writes[1:])), "order")
    placeholder = False
    if _only_target(nodes[0], label):
        n = nodes[0]
        value = n.value
        if isinstance(value, ast.Constant) and value.value is None:
            st = writes[0]
            require(
                isinstance(st, ir.IRAssignConst)
                and st.lit_val is None
                and _span(st) == _span(value),
                "placeholder",
            )
            placeholder = True
            nodes = nodes[1:]
            writes = writes[1:]
    require(nodes and writes, "missing")
    if len(nodes) == 1 and _only_target(nodes[0], label):
        value = nodes[0].value
        require(
            len(writes) == 1
            and isinstance(value, ast.Call)
            and _bare_name(value.func, "property")
            and isinstance(writes[0], ir.IRCallStmt)
            and writes[0].target == label,
            "alias-form",
        )
        rows = _valid_calls(w, unit, writes[0], value)
        form = "explicit"
    else:
        rows = _decorated(w, unit, nodes, writes)
        form = "decorated"
    if placeholder:
        form += "_after_none"
    evidence = tuple(st.stmt_id for st in writes)
    return [
        Accessor(unit.qualname, label, action, target, st.stmt_id, call.stmt_id, evidence, form)
        for action, target, st, call in rows
    ]


class Catalogue:
    def __init__(self, w, count):
        self.w = w
        self.options = defaultdict(dict)
        for c, unit in sorted(w.classes.items()):
            body = w.lens.classes[c]
            names = set()
            for node in body.body:
                if isinstance(node, ast.FunctionDef) and any(
                    _bare_name(x, "property") for x in node.decorator_list
                ):
                    names.add(node.name)
                elif (
                    isinstance(node, (ast.Assign, ast.AnnAssign))
                    and isinstance(node.value, ast.Call)
                    and _bare_name(node.value.func, "property")
                ):
                    targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
                    names.update(x.id for x in targets if isinstance(x, ast.Name))
            if not names:
                continue
            if _shadow(w, unit, body):
                count["shadowed"] += len(names)
                continue
            for name in sorted(names):
                try:
                    items = walk(w, body, unit, name)
                except Refused as err:
                    count["declined_" + str(err)] += 1
                    continue
                for item in items:
                    count["signed_" + item.form] += 1
                    self.options[name, item.action][c] = item

    def member(self, c, label, action):
        entries = self.options.get((label, action), {})
        for owner in self.w.order(c):
            if owner in entries:
                return entries[owner]
            if label in self.w.index.writes.get(owner, ()) or self.w.binding.get(
                (self.w.classes[owner].scope_id, label)
            ):
                return None
        return None
