"""Check a keyword dictionary from the actual function or closure entry.

Track the chosen first traversal to the operation, including earlier
siblings and the assignment that creates each dict.copy result. A shadow,
unmodelled mutation or escape invalidates just the spelling concerned.
No dictionary content, normal return or branch is inferred at publication.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31 import forward_shape
from pythonstan.tcb_core.gates.indirection_v31.protocol_operand import _decl
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Step
from pythonstan.tcb_core.gates.indirection_v31.unpack_sequence import Packet, frame
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require


def _ancestors(fn, expr, parents):
    # Follow only a source path to this expression. Never treat an effect
    # from a sibling of the active if-arm as a reaching definition.
    n = expr
    route = []
    for _ in range(64):
        parent = parents.get(n)
        require(parent, "control")
        route.append((parent, n))
        if parent is fn:
            return tuple(reversed(route))
        n = parent
    raise Refused("depth")


def _prefix(parent, k):
    if isinstance(parent, ast.If):
        yield parent.test
    elif isinstance(parent, ast.For):
        require(k == "body", "iteration")
        yield parent.iter
        yield parent.target
    elif isinstance(parent, ast.With):
        for x in parent.items:
            yield x.context_expr
            if x.optional_vars:
                yield x.optional_vars
    elif isinstance(parent, ast.Try):
        require(k == "body", "exception")
    else:
        require(isinstance(parent, ast.FunctionDef), "body")


def _earlier(parent, child):
    for k in ("body", "orelse", "finalbody"):
        block = getattr(parent, k, None)
        if not isinstance(block, list) or child not in block:
            continue
        yield from _prefix(parent, k)
        yield from block[: block.index(child)]
        return
    if isinstance(parent, ast.Assign):
        require(child is parent.value, "store")
        return
    if isinstance(parent, (ast.keyword, ast.Return, ast.Yield, ast.YieldFrom, ast.Expr, ast.Await)):
        return
    if isinstance(parent, (ast.Call, ast.Tuple, ast.List, ast.Set)):
        for x in ast.iter_child_nodes(parent):
            if x is child:
                break
            yield x
        return
    require(isinstance(parent, ast.If) and child is parent.test, "context")


def _read(node, parents, fn):
    if not isinstance(node.ctx, ast.Load):
        return False
    parent = parents[node]
    if isinstance(parent, ast.Dict):
        return any(k is None and v is node for k, v in zip(parent.keys, parent.values, strict=True))
    if isinstance(parent, (ast.If, ast.IfExp)) and parent.test is node:
        return False
    if isinstance(parent, ast.Subscript) and parent.value is node:
        # A literal subscript might require a nonempty entry packet.
        return False
    return family._mapping_effect(node, parents, fn) == ("read", None)


def _copy(roots, u, node, st, live):
    if (
        not isinstance(node, ast.Assign)
        or len(node.targets) != 1
        or not isinstance(node.targets[0], ast.Name)
    ):
        return
    name = node.targets[0].id
    expr = node.value
    if not (
        isinstance(expr, ast.Call)
        and not expr.args
        and not expr.keywords
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "copy"
        and isinstance(expr.func.value, ast.Name)
        and expr.func.value.id in live
    ):
        return
    refs = [
        x
        for x in roots.w.binding.get((u.scope_id, name), ())
        if isinstance(x, ir.IRCallStmt)
        and _span(x) == _span(expr)
        and not x.pos_args
        and not x.kw_args
    ]
    require(len(refs) == 1, "copy")
    op = refs[0]
    read = roots.w.single(u, op.func_var)
    require(
        isinstance(read, ir.IRLoadAttr)
        and read.base_var == expr.func.value.id
        and read.attr_name == "copy"
        and _span(read) == _span(expr.func)
        and precedes(u, read, op)
        and precedes(u, op, st)
        and all(x.stmt_id not in u.compiler_only_dispatch_ids for x in (op, read)),
        "copy-order",
    )
    return name, (*live[read.base_var], Step("dict-copy", op.stmt_id, u.qualname + "." + name))


def _local(roots, u, st, fn, expr, raw):
    p = {n: o for o in ast.walk(fn) for n in ast.iter_child_nodes(o)}
    start = u.param_sig.kwarg_name
    require(start and start in u.local_vars, "kw-formal")
    live = {start: ()}
    for parent, child in _ancestors(fn, expr, p):
        for node in _earlier(parent, child):
            copied = _copy(roots, u, node, st, live)
            for n in ast.walk(node):
                if isinstance(n, ast.Name) and n.id in live and not _read(n, p, fn):
                    del live[n.id]
                if isinstance(
                    n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef, ast.ExceptHandler)
                ):
                    live.pop(n.name, None)
                if isinstance(n, (ast.Import, ast.ImportFrom)):
                    for a in n.names:
                        live.pop(a.asname or a.name.split(".")[0], None)
            if copied:
                name, trail = copied
                require(len(trail) <= 4, "depth")
                live[name] = trail
            require(live, "no-packet")
    # The receiver and preceding arguments are evaluated before **d.
    # A mutation in any of those expressions voids the selected transfer.
    for n in ast.walk(expr):
        if isinstance(n, ast.Name) and n.id == raw:
            require(_read(n, p, fn), "argument-edit")
    require(raw in live, "unused")
    return live[raw]


def _capture(roots, u, raw):
    owner = roots.bodies.source_owner(u, raw)
    require(
        owner and owner is not u and owner.param_sig and owner.param_sig.kwarg_name == raw, "cell"
    )
    fn = roots.bodies.get(owner)
    require(
        isinstance(fn, ast.FunctionDef) and not roots.w.binding.get((owner.scope_id, raw)),
        "captured-write",
    )
    # Competing writes through a sibling free variable invalidate a
    # purported entry dict even if its use has a unique nesting address.
    parents = {n: k for k in ast.walk(fn) for n in ast.iter_child_nodes(k)}
    for x in ast.walk(fn):
        if isinstance(x, ast.Name) and x.id == raw:
            require(_read(x, parents, fn), "cell-escape")
    trail = []
    cursor = u
    while cursor is not owner:
        entry = roots.bodies.entries.get(cursor.scope_id)
        require(entry and len(trail) < 6, "cell-chain")
        trail.append(Step("dict-capture", entry.stmt_id, raw))
        cursor = roots.w.units[cursor.parent_scope_id]
    return owner, tuple(reversed(trail))


def keywords(roots, u, call, expr, stats):
    keys = [v for k, v in call.kw_args if k is None]
    orig = [x.value for x in expr.keywords if x.arg is None]
    require(
        len(keys) == len(orig) == 1
        and isinstance(orig[0], ast.Name)
        and orig[0].id == keys[0]
        and all(not b for _, b in call.pos_args),
        "mapping",
    )
    name = keys[0]
    fn = roots.bodies.get(u)
    require(isinstance(fn, ast.FunctionDef), "host")
    if name in u.free_vars:
        own, steps = _capture(roots, u, name)
        mode = "capture"
    else:
        own = u
        steps = _local(roots, u, call, fn, expr, name)
        mode = "copy" if steps else "entry"
    parent = roots.w.units[own.parent_scope_id]
    entry = _decl(parent, own)
    host = frame(roots.w, own)
    # The receiver formal is distinct. Every emitted shape must be
    # admissible in the supplier frame as well as the final callee.
    require(forward_shape._incoming(host, 0, set(), stats), "entry-bind")
    return Packet((0,), (), (Step("dict-entry", entry.stmt_id, own.qualname), *steps), mode)
