"""Find conditional dynamic receiver calls through an actual variadic signature.

Only user-defined method statements are candidates. Pack witnesses concern
the normal invocation under a possible input shape, never physical values.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31 import forward_shape
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol


def _valid(w, u):
    return (
        u.kind is ir.ScopeKind.FUNCTION
        and u.param_sig
        and symbol(norm(u.qualname))
        and len(w.keys.get(u.qualname, ())) == 1
        and u.qualname not in w.lens.ambiguous
        and u.qualname in w.lens.defs
    )


def _receiver(w, u, load):
    name = load.base_var
    p = w.units.get(u.parent_scope_id)
    sig = u.param_sig
    formals = (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
    strong = bool(p and p.kind is ir.ScopeKind.CLASS and family._first(u) == name)
    require(not strong, "first")
    rows = w.binding.get((u.scope_id, name), ())
    if not rows:
        require(name in formals, "free")
        return "formal", load.stmt_id
    require(len(rows) == 1 and name not in formals, "ambiguous")
    node = rows[0]
    require(precedes(u, node, load) and node.stmt_id not in u.compiler_only_dispatch_ids, "order")
    if isinstance(node, ir.IRLoadAttr):
        return "field", node.stmt_id
    if isinstance(node, ir.IRLoadSubscr):
        return "indexed", node.stmt_id
    if isinstance(node, ir.IRCallStmt):
        require(node.func_var != "super", "super")
        return "factory", node.stmt_id
    require(isinstance(node, ir.IRCopyVar), "constant")
    first = w.single(u, node.source)
    require(
        first
        and precedes(u, first, node)
        and not isinstance(first, (ir.IRAssignConst, ir.IRAllocObj)),
        "source",
    )
    return "bound", node.stmt_id


def _body(w, member):
    fn = w.lens.defs[member.scope.qualname].node
    require(
        isinstance(fn, ast.FunctionDef)
        and member.binding in ("method", "classmethod", "staticmethod"),
        "binding",
    )
    if fn.decorator_list:
        require(
            len(fn.decorator_list) == 1
            and isinstance(fn.decorator_list[0], ast.Name)
            and fn.decorator_list[0].id == member.binding
            and member.binding != "method",
            "decorated",
        )


def _operand(expr, load):
    require(
        isinstance(expr.func, ast.Attribute)
        and _span(expr.func) == _span(load)
        and expr.func.attr == load.attr_name,
        "operand",
    )
    node = expr.func.value
    if isinstance(node, ast.Name):
        require(node.id == load.base_var, "name")
    else:
        require(isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)), "base-form")
        if isinstance(node, ast.Call):
            require(not (isinstance(node.func, ast.Name) and node.func.id == "super"), "super")


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.declared = defaultdict(set)
        self.expressions = {}
        for c in w.classes:
            if not symbol(norm(c)):
                continue
            for n in w.lens.classes[c].body:
                if isinstance(n, ast.FunctionDef) and n.name not in ("__new__", "__init__"):
                    self.declared[n.name].add(c)

    def _site(self, u, call):
        w = self.w
        require(_valid(w, u), "scope")
        load = w.single(u, call.func_var)
        require(
            isinstance(load, ir.IRLoadAttr)
            and precedes(u, load, call)
            and load.stmt_id not in u.compiler_only_dispatch_ids,
            "callee",
        )
        require(load.attr_name in self.declared, "external")
        if u.scope_id not in self.expressions:
            calls = defaultdict(list)
            for x in ast.walk(w.lens.defs[u.qualname].node):
                if isinstance(x, ast.Call):
                    calls[_span(x)].append(x)
            self.expressions[u.scope_id] = calls
        sites = self.expressions[u.scope_id][_span(call)]
        require(len(sites) == 1, "span")
        expr = sites[0]
        _operand(expr, load)
        mode, root = _receiver(w, u, load)
        require(len(self.declared[load.attr_name]) <= 64, "width")
        return expr, load, mode, root

    def _prove(self, u, call, cls, expr, load, mode, root):
        w = self.w
        member = w.member(cls, load.attr_name)
        require(
            member
            and _valid(w, member.scope)
            and member.scope.parent_scope_id == w.classes[cls].scope_id,
            "method",
        )
        _body(w, member)
        site = family.Site(u, call, load.base_var, cls, None, load.attr_name, True)
        pack = forward_shape.checked(w, site, member, expr, self.stats)
        text = str((pack.extra, pack.lower, pack.upper))
        require(len(text) <= 512, "size")
        steps = [Step("source-" + mode, root, u.qualname)]
        for f, r, target in pack.steps:
            steps += [Step("update-operand", f, target), Step("producer-keys", r, target)]
        steps.extend(
            [
                Step("open-base", load.stmt_id, cls),
                Step("entry-shape", call.stmt_id, text),
                Step("bind", call.stmt_id, member.scope.qualname),
            ]
        )
        return Candidate(
            u.qualname,
            member.scope.qualname,
            _span(call),
            call.stmt_id,
            "variadic." + mode,
            "structural",
            tuple(steps),
            ("entry-shape", "host-activation", "nominal-receiver", "open-path"),
        )

    def scan(self, focus=None):
        out = []
        for u, call in self.w.layout.values():
            if not isinstance(call, ir.IRCallStmt) or (
                focus is not None and call.stmt_id not in focus
            ):
                continue
            if call.stmt_id in u.compiler_only_dispatch_ids or not (
                any(b for _, b in call.pos_args) or any(k is None for k, v in call.kw_args)
            ):
                continue
            self.stats["considered"] += 1
            try:
                where = self._site(u, call)
            except Refused as e:
                self.stats["skip_" + str(e)] += 1
                continue
            for cls in sorted(self.declared[where[1].attr_name]):
                self.stats["class_checks"] += 1
                try:
                    out.append(self._prove(u, call, cls, *where))
                except Refused as e:
                    self.stats["refused_" + str(e)] += 1
        self.stats["native_binds"] = self.stats["entry_binds"] + self.stats["exit_binds"]
        return out
