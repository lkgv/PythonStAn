"""Bind a decorator factory, the closure it returns, and the wrapped function.

Every application is an IR call. Resolve explicit actuals and rest dictionaries
in the lexical activation that allocated them. Never invent an empty expansion.
"""

from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import backward as b
from pythonstan.tcb_core.gates.indirection_v31.p03_support import Ref, Token, terminal, unique
from pythonstan.tcb_core.gates.indirection_v31.subscribers import bare, step


def _observer(ss, u, name, op):
    if isinstance(op, ir.IRLoadAttr):
        uses = ss.uses.get((u.scope_id, op.target), ())
        return (
            op.attr_name in ("get", "keys", "items", "values")
            and len(uses) == 1
            and terminal(uses[0])
            and uses[0].func_var == op.target
        )
    if terminal(op):
        if op.func_var == "len" and op.pos_args == ((name, False),) and bare(ss, u, "len"):
            return True
        if any(v == name for v, _ in op.pos_args) or any(
            k is not None and v == name for k, v in op.kw_args
        ):
            return False
        return any(k is None and v == name for k, v in op.kw_args)
    return False


def _flow(ss, u, op, chain, key):
    owner = ss.scope_for(u, key)
    if not owner or not owner.param_sig or owner.param_sig.kwarg_name != key:
        return
    p = unique([z for z in chain.packets if z.frame.uid == owner.scope_id])
    if p is None or ss.writes.get((owner.scope_id, key)):
        return
    # A cell with ambiguous mutation cannot supply a concrete pack.
    for home in (u,) if u is owner else (owner, u):
        for use in ss.uses.get((home.scope_id, key), ()):
            if home is u and ss.pos[use.stmt_id] >= ss.pos[op.stmt_id]:
                continue
            if not _observer(ss, home, key, use):
                return
    return p.keys


def call(ss, u, op, chain, t):
    data = b.endpoint(ss, t)
    if not data or t.kind != "fn":
        return
    fn, recv, _ = data
    if any(star for _, star in op.pos_args):
        return b.apply(ss, u, op, fn, recv, chain.packets[-1], t)
    args = tuple(Ref(u.scope_id, x, op.stmt_id) for x, _ in op.pos_args)
    kw = []
    steps = []
    for key, raw in op.kw_args:
        if key is None:
            pack = _flow(ss, u, op, chain, raw)
            if pack is None:
                ss.stats["open_keywords"] += 1
                return
            kw.extend(pack)
            steps.append(step("closure-pack", op, raw))
        else:
            kw.append((key, Ref(u.scope_id, raw, op.stmt_id)))
    if len(set(k for k, _ in kw)) != len(kw):
        return
    plan = b._signature(ss, u, op, fn, recv, args, kw)
    if not plan:
        return
    return b.Bound(*plan, (*t.path, *steps, step("bind", op, fn.qualname)), t.gaps)


def closure(ss, chain, depth=2):
    if depth < 0:
        return
    unit = ss.w.units[chain.packets[-1].frame.uid]
    for end in ss.returns.get(unit.scope_id, ())[:16]:
        val = ss.defined(unit, end.value_var)
        if not val or ss.pos[val.stmt_id] >= ss.pos[end.stmt_id]:
            continue
        marker = step("return", end, unit.qualname)
        if isinstance(val, ir.IRFuncDef) and not val.decorator_vars:
            inner = ss.w.units[val.child_scope_id]
            if ss.known.get(inner.qualname) is not inner:
                continue
            fn = Token("fn", inner.qualname, data=(None, chain.env)).hop(
                "closure", val.stmt_id, inner.qualname
            )
            yield chain.append(marker), fn
        elif terminal(val) and depth and b._readable(ss, unit, val):
            for t in ss.read(unit, val.func_var, chain.env, val.stmt_id):
                child = ss.known.get(t.name)
                if child is None or t.kind != "fn" or ss.owner(child) is not unit:
                    continue
                plan = call(ss, unit, val, chain, t)
                if plan:
                    for proof, nested in closure(ss, chain.extend(plan), depth - 1):
                        yield proof.append(marker), nested


def paired(ss, packet):
    site = packet.frame.site
    host, decorator = ss.w.layout[site]
    if not decorator.target:
        return
    applications = ss.uses.get((host.scope_id, decorator.target), ())
    for apply in applications:
        if not terminal(apply) or apply.func_var != decorator.target or apply.kw_args:
            continue
        if not apply.target or apply.pos_args != ((apply.target, False),):
            continue
        defs = ss.written(host, apply.target, apply.stmt_id)
        if len(defs) != 1 or not isinstance(defs[0], ir.IRFuncDef):
            continue
        definition = defs[0]
        if definition.decorator_vars != (decorator.target,):
            continue
        if not ss.pos[site] < ss.pos[definition.stmt_id] < ss.pos[apply.stmt_id]:
            continue
        yield host, apply


def wrappers(ss, chain):
    for host, app in paired(ss, chain.packets[-1]):
        for res, fn in closure(ss, chain):
            plan = call(ss, host, app, res, fn)
            if plan:
                yield res.append(
                    step("decorate", app, app.target), issues=("return-branch",)
                ).extend(plan)


def creators(ss, chain):
    frame = chain.packets[-1].frame
    unit = ss.w.units[frame.uid]
    # Require the wrapped function itself as a direct actual to this call.
    host, app = ss.w.layout[frame.site]
    values = {
        k: v
        for k, v in frame.actuals
        if isinstance(v, Ref)
        and v.uid == host.scope_id
        and v.name == app.target
        and v.before == frame.site
    }
    for st in unit.stmts:
        if not terminal(st) or not b._readable(ss, unit, st):
            continue
        forwarded = {v for v, star in st.pos_args if not star} | {
            v for k, v in st.kw_args if k is not None
        }
        names = forwarded & values.keys()
        if not names or any(ss.written(unit, v, st.stmt_id) for v in names):
            continue
        for t in ss.read(unit, st.func_var, chain.env, st.stmt_id):
            plan = call(ss, unit, st, chain, t)
            if not plan:
                continue
            for k, ref in plan.frame.actuals:
                if not isinstance(ref, Ref) or ref.name not in names or ref.uid != frame.uid:
                    continue
                for value in ss.resolve(ref, chain.env, 10):
                    if value.kind == "fn" and any(
                        v.operation == "actual" and v.site == frame.site for v in value.path
                    ):
                        yield (
                            chain.append(*value.path, issues=("wrapper-branch",)).extend(plan),
                            k,
                            value,
                        )
