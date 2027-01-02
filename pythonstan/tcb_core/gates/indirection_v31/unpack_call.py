"""Conditional dispatch for forwarded keyword copies and constructed sequences.

Never constructs an argument dictionary from a proposed target's needs.
The fixed operands and all source-derived lengths must pass the native
binder. These paths are terminal. They cannot activate a body.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31 import unpack_keywords, unpack_sequence, variadic_use
from pythonstan.tcb_core.gates.indirection_v31.protocol_operand import Root, Roots
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_table_v31 import var


def _loop(roots, u, load):
    w = roots.w
    raw = load.base_var
    copy = w.single(u, raw)
    require(isinstance(copy, ir.IRCopyVar) and precedes(u, copy, load), "receiver-origin")
    sub = w.single(u, copy.source)
    require(isinstance(sub, ir.IRLoadSubscr) and precedes(u, sub, copy), "receiver-component")
    pack = w.single(u, sub.base_var)
    idx = w.single(u, sub.index_var)
    require(
        isinstance(pack, ir.IRCallStmt)
        and pack.func_var == "$opaque_unpack"
        and len(pack.pos_args) == 1
        and not pack.pos_args[0][1]
        and not pack.kw_args
        and isinstance(idx, ir.IRAssignConst)
        and type(idx.lit_val) is int
        and precedes(u, pack, sub)
        and precedes(u, idx, sub),
        "receiver-iteration",
    )
    point = w.single(u, pack.pos_args[0][0])
    require(
        isinstance(point, ir_ops.IRUnaryOp)
        and point.op.name == "ITER_NEXT"
        and precedes(u, point, pack),
        "iteration",
    )
    head = w.single(u, point.operand_var)
    require(
        isinstance(head, ir_ops.IRUnaryOp)
        and head.op.name == "ITER_INIT"
        and precedes(u, head, point),
        "iterable",
    )
    node = roots.expression(u, point, ast.For)
    require(
        node
        and isinstance(node.target, (ast.Tuple, ast.List))
        and _span(node.target) == _span(sub)
        and 0 <= idx.lit_val < len(node.target.elts)
        and all(isinstance(x, ast.Name) for x in node.target.elts)
        and node.target.elts[idx.lit_val].id == raw
        and _span(node.target.elts[idx.lit_val]) == _span(copy)
        and any(
            _span(s)[:2] <= _span(load)[:2] and _span(load)[2:] <= _span(s)[2:] for s in node.body
        ),
        "loop-target",
    )
    path = (head, point, pack, idx, sub, copy)
    require(not any(st.stmt_id in u.compiler_only_dispatch_ids for st in path), "compiler")
    steps = (
        ("iterable", head.stmt_id, raw),
        ("loop-component", sub.stmt_id, str(idx.lit_val)),
        ("receiver-copy", copy.stmt_id, raw),
    )
    return Root("component", raw, copy.stmt_id, steps, (var(u.scope_id, raw),))


def _target(st, target, packet, meter):
    named = tuple((k, v) for k, v in st.kw_args if k is not None)
    params = (*named, *((k, None) for k in packet.keys))
    require(len(params) == len({k for k, _ in params}), "duplicate-keys")
    for size in packet.sizes:
        pos = tuple(i for v, star in st.pos_args for i in ((None,) * size if star else (v,)))
        meter["exit_binds"] += 1
        require(
            bind(target, st, None, (pos, params), bound=target.binding != "staticmethod")
            is not None,
            "arity",
        )
    return str((packet.sizes, packet.keys))


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.chain = family.Lineage(w, family._public)
        self.roots = Roots(w, self.chain)
        self.declared = defaultdict(set)
        self.desc = defaultdict(set)
        for c in sorted(w.classes):
            if not symbol(norm(c)):
                continue
            for parent in self.chain.local_order(c):
                self.desc[parent].add(c)
            for fn in w.lens.classes[c].body:
                if isinstance(fn, ast.FunctionDef) and fn.name not in family._FORBID:
                    self.declared[fn.name].add(c)

    def _need(self, u, st):
        fn = self.roots.bodies.get(u)
        require(isinstance(fn, ast.FunctionDef) and u.param_sig, "owner")
        expr = self.roots.expression(u, st, ast.Call)
        load = self.w.single(u, st.func_var)
        require(
            expr
            and isinstance(load, ir.IRLoadAttr)
            and load.stmt_id not in u.compiler_only_dispatch_ids
            and load.attr_name in self.declared
            and precedes(u, load, st),
            "target",
        )
        variadic_use._operand(expr, load)
        root = self.roots.inspect(u, load.base_var, load)
        if not root:
            root = _loop(self.roots, u, load)
        if root.kind == "first" and len(root.uses) == 1:
            host = family._host(self.w, u)
            require(host, "method-owner")
            site = family._site(self.w, u, st, host)
            require(site and not site.pivot, "first")
            queue = self.desc[root.direct]
        elif root.direct:
            site = None
            queue = {root.direct}
        else:
            site = None
            queue = self.declared[load.attr_name]
        require(0 < len(queue) <= 64, "width")
        return expr, load, root, site, sorted(queue)

    def _check(self, u, st, expr, load, root, site, c):
        m = family._method(self.chain, site, c) if site else self.chain.member(c, load.attr_name)
        require(m and variadic_use._valid(self.w, m.scope), "method")
        variadic_use._body(self.w, m)
        if any(b for _, b in st.pos_args):
            packet = unpack_sequence.positional(
                self.roots, u, st, expr, c if site else None, self.stats
            )
        else:
            packet = unpack_keywords.keywords(self.roots, u, st, expr, self.stats)
        shape = _target(st, m, packet, self.stats)
        dest = m.scope.qualname
        steps = (
            *(Step(op, s, name) for op, s, name in root.steps),
            *packet.steps,
            Step("checked-receiver", load.stmt_id, c),
            Step("argument-shape", st.stmt_id, shape),
            Step("bind", st.stmt_id, dest),
        )
        return Candidate(
            u.qualname,
            dest,
            _span(st),
            st.stmt_id,
            "unpack." + packet.mode + "." + root.kind,
            "structural",
            steps,
            ("entry-path", "host-activation", "possible-receiver", "normal-bind"),
        )

    def scan(self, focus=None):
        output = []
        for u, st in self.w.layout.values():
            if not isinstance(st, ir.IRCallStmt) or (focus is not None and st.stmt_id not in focus):
                continue
            if st.stmt_id in u.compiler_only_dispatch_ids or not (
                any(b for _, b in st.pos_args) or any(k is None for k, _ in st.kw_args)
            ):
                continue
            self.stats["considered"] += 1
            try:
                req = self._need(u, st)
            except Refused as e:
                self.stats["skip_" + str(e)] += 1
                continue
            for c in req[-1]:
                self.stats["class_checks"] += 1
                try:
                    output.append(self._check(u, st, *req[:-1], c))
                except Refused as e:
                    self.stats["refused_" + str(e)] += 1
        self.stats["native_binds"] = sum(
            self.stats[k] for k in ("entry_binds", "exit_binds", "helper_binds")
        )
        return output


def guard(engine, row):
    from pythonstan.tcb_core.gates.indirection_v31.protocol_release import _classes

    w = engine.world
    for step in row.path:
        if step.operation not in ("helper-receiver", "checked-receiver"):
            continue
        u, read = w.layout[step.site]
        require(isinstance(read, ir.IRLoadAttr), "receiver")
        place = var(u.scope_id, read.base_var)
        known = _classes(w, place)
        if known is None and place in engine.ev.known:
            known = {c for _, _, c, _ in engine.ev.anchors.get(place, ())}
        require(known is None or step.symbol in known, "closed_receiver")
