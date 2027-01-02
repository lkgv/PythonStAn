"""Check callback installations in a dynamically created class dictionary.

Prove each route against the signed creation, packed options, registration
and terminal method dispatch. No class, instance or reachability fact is
synthesized for the dynamic declaration.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import capture, dynamic_base as bases
from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import (
    Binder,
    Failure,
    Function,
    Keywords,
    Shape,
    scalar,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Proposal,
    Token,
    _span,
    first,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.subscribers import step


def _identity(ss, u, value, param):
    if isinstance(value, ir.IRCopyVar) and value.source == param:
        return True
    if (
        bases.builtin(ss, u, value, "staticmethod")
        and value.pos_args == ((param, False),)
        and not value.kw_args
    ):
        return False
    return None


def installed(ss, u, source, field, formal, chain):
    if field == formal:
        return True, ()
    val = unique(ss.written(u, field, source.stmt_id))
    found = _identity(ss, u, val, formal)
    if found is not None:
        return found, (step("method-source", val, formal),)
    if not isinstance(val, ir.IRCopyVar):
        return
    node = bases.ast_value(ss, u, val, ast.IfExp)
    if not node or not isinstance(node.test, ast.Name):
        return
    flags = ss.read(u, node.test.id, chain.env, val.stmt_id)
    if len(flags) != 1 or flags[0].kind != "bool" or flags[0].name not in ("True", "False"):
        return
    selected = node.body if flags[0].name == "True" else node.orelse
    branch = unique(
        [z for z in ss.written(u, val.source, val.stmt_id) if _span(z) == _span(selected)]
    )
    result = _identity(ss, u, branch, formal)
    if result is not None:
        return result, (step("mode", val, node.test.id), step("method-source", branch, formal))


def _entries(ss, u, lit):
    if (
        not isinstance(lit, ir.IRAllocObj)
        or lit.alloc_kind != "dict"
        or len(lit.key_vars) != len(lit.elem_vars)
    ):
        return
    result = {}
    for name, raw in zip(lit.key_vars, lit.elem_vars, strict=True):
        z = ss.defined(u, name)
        if not isinstance(z, ir.IRAssignConst) or type(z.lit_val) is not str:
            return
        if z.lit_val in result:
            return
        result[z.lit_val] = raw
    return result


def _contents(ss, u, body, creator, chain):
    if ss.uses.get((u.scope_id, body.target)) != [creator]:
        return
    excluded = set()
    lit = body
    if bases.builtin(ss, u, body, "dict"):
        if len(body.pos_args) != 1 or body.pos_args[0][1]:
            return
        lit = ss.defined(u, body.pos_args[0][0])
        if not lit or ss.uses.get((u.scope_id, lit.target)) != [body]:
            return
        for key, raw in body.kw_args:
            if key is not None:
                excluded.add(key)
            else:
                rest = capture._flow(ss, u, body, chain, raw)
                if rest is None:
                    return
                excluded.update(k for k, v in rest)
    fields = _entries(ss, u, lit)
    if not fields or {"__call__", "__new__", "__init__", "__getattribute__"} & (
        fields.keys() | excluded
    ):
        return
    return lit, {k: v for k, v in fields.items() if k not in excluded}


def _objects(ss, u, chain, formal):
    for op in u.stmts:
        if not terminal(op) or not op.target:
            continue
        built = bases.creation(ss, u, op)
        if not built:
            continue
        parent, body = built
        allocate = unique(ss.uses.get((u.scope_id, op.target), ()))
        if (
            not terminal(allocate)
            or allocate.func_var != op.target
            or allocate.pos_args
            or allocate.kw_args
        ):
            continue
        if ss.call(u, allocate) is None:
            continue
        ns = _contents(ss, u, body, op, chain)
        if not ns:
            continue
        lit, values = ns
        for name, field in values.items():
            mode = installed(ss, u, lit, field, formal, chain)
            if mode is None:
                continue
            bound, steps = mode
            proof = chain.append(
                *steps,
                step("write", lit, name),
                step("namespace", body, "literal"),
                step("base", parent, "single"),
                step("construct", op, name),
                step("instantiate", allocate, name),
                issues=("dynamic-class", "constructor-completion"),
            )
            yield parent, allocate, name, bound, proof


def _initialized(ss, cls, allocate):
    receiver = Token("object", cls)
    for name in ("__new__", "__init__"):
        member = ss.member(cls, name)
        if not member:
            continue
        arg = Token("class", cls) if name == "__new__" else receiver
        try:
            Binder(ss.stats).bind(Function(member.scope, arg), Shape(), allocate.stmt_id)
        except Failure:
            ss.stats["constructor_rejected"] += 1
            return False
    return True


def _sites(ss, cls, chain):
    dispatch = ss.member(cls, "__call__")
    if dispatch and dispatch.binding == "method":
        yield (
            dispatch.scope,
            chain.append(
                step("invoker", ss.defs[dispatch.scope.scope_id], dispatch.scope.qualname)
            ),
        )
    for host, op in ss.attrs.get("__call__", ())[:32]:
        if not isinstance(op, ir.IRStoreAttr):
            continue
        names = ss.read(host, op.base_var, (), op.stmt_id)
        if len(names) != 1 or names[0].kind != "class" or names[0].name != cls:
            continue
        for value in ss.read(host, op.value_var, (), op.stmt_id):
            if value.kind != "fn" or value.data[0] is not None:
                continue
            fn = ss.known.get(value.name)
            if fn and first(fn):
                yield (
                    fn,
                    chain.append(
                        *names[0].path,
                        *value.path,
                        step("class-replacement", op, cls),
                        issues=(*names[0].gaps, *value.gaps, "replacement-order"),
                    ),
                )


def _shape(ss, host, op):
    sig = host.param_sig
    pos = []
    kw = {}
    unknown = False
    for raw, star in op.pos_args:
        if star and (raw != sig.vararg_name or ss.written(host, raw, op.stmt_id)):
            return
        pos.append(None if star else scalar("argument"))
    for k, raw in op.kw_args:
        if k is None:
            if unknown or raw != sig.kwarg_name or ss.written(host, raw, op.stmt_id):
                return
            if any(
                ss.pos[x.stmt_id] < ss.pos[op.stmt_id]
                and isinstance(x, (ir.IRStoreSubscr, ir.IRStoreAttr))
                for x in ss.uses.get((host.scope_id, raw), ())
            ):
                return
            unknown = True
        else:
            kw[k] = scalar("explicit")
    excluded = (set(sig.pos_or_kw_params) | set(sig.kwonly_params)) - kw.keys()
    return Shape(tuple(pos), Keywords(tuple(kw.items()), unknown, frozenset(excluded)))


def _uses(ss, u, key):
    for op in u.stmts:
        if not terminal(op) or op.stmt_id in u.compiler_only_dispatch_ids or ss.call(u, op) is None:
            continue
        st = ss.defined(u, op.func_var)
        if not isinstance(st, ir.IRLoadAttr) or st.attr_name != key:
            continue
        if st.base_var != first(u) or ss.written(u, st.base_var, st.stmt_id):
            continue
        shape = _shape(ss, u, op)
        if shape:
            yield st, op, shape


def _forward(ss, proof, cls, key, bound, wrapped):
    fn = ss.known[wrapped.name]
    recv = Token("object", cls) if bound else None
    for host, chain in _sites(ss, cls, proof):
        for st, op, shape in _uses(ss, host, key):
            try:
                trial = Binder(ss.stats).bind(Function(fn, recv), shape, op.stmt_id)
            except Failure:
                ss.stats["rejected_arity"] += 1
                continue
            n, labels = trial.completion
            mode = "bound" if bound else "static"
            facts = chain.append(
                step("dispatch-" + mode, st, key),
                step("packet", op, str(n) + ":" + ",".join(labels)),
                step("bind", op, fn.qualname),
                issues=(*trial.proof.gaps, "dynamic-receiver", "external-invocation"),
            )
            facts = facts.append(issues=("existential-arguments",) if trial.open else ())
            yield Proposal(
                host.qualname,
                fn.qualname,
                _span(op),
                op.stmt_id,
                "class." + mode,
                "conditional",
                facts.path,
                tuple(sorted(facts.issues)),
            )


def dispatch(ss, chain, formal, wrapped):
    u = ss.w.units[chain.packets[-1].frame.uid]
    if ss.writes.get((u.scope_id, formal)):
        return
    for parent, alloc, name, bound, link in _objects(ss, u, chain, formal):
        for proof, cls in bases.base_class(ss, chain, parent):
            if not _initialized(ss, cls, alloc):
                continue
            joined = proof.append(*link.path, issues=link.issues)
            yield from _forward(ss, joined, cls, name, bound, wrapped)
