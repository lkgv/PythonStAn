"""Terminal argument-shape witnesses for forwarding local class receivers.

A successful check proves simultaneous Python source and target arities. It
does not witness concrete values, executable path predicates, or a unique class.
Every resulting edge stays conditional, and no argument flows into a body.
"""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_protocol_v31 import _pristine

_MAX_SPREAD = 16
_MAX_CLASSES = 256
_MAX_TARGETS = 32


@dataclass(frozen=True, slots=True)
class Carrier:
    kind: str
    raw: str
    amount: int = 0
    keys: tuple = ()


@dataclass(frozen=True, slots=True)
class Payload:
    source: object
    site: object
    seq: Carrier
    mapping: Carrier


@dataclass(frozen=True, slots=True)
class Result:
    cls: str
    target: object
    shape: tuple
    reason: str


def _safe_use(node, parents, kind):
    parent = parents.get(node)
    outer = parents.get(parent)
    if kind == "args":
        return (
            isinstance(parent, ast.Starred) and isinstance(outer, ast.Call) and parent in outer.args
        )
    if kind == "kwargs":
        return (
            isinstance(parent, ast.keyword) and parent.arg is None and isinstance(outer, ast.Call)
        )
    return False


def _formal(w, u, fn, node, raw, sequence, parents):
    if not isinstance(node, ast.Name) or node.id != raw or not isinstance(node.ctx, ast.Load):
        return
    sig = u.param_sig
    if not sig or raw == family._first(u) or raw in dict(u.cell_bindings):
        return
    if w.binding.get((u.scope_id, raw)) or raw in u.free_vars:
        return
    if raw in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params):
        role = "formal"
    elif sequence and raw == sig.vararg_name:
        role = "args"
    elif not sequence and raw == sig.kwarg_name:
        role = "kwargs"
    else:
        return
    for n in ast.walk(fn):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("exec", "eval", "vars", "locals")
        ):
            return
        if (
            isinstance(n, ast.Name)
            and n.id == raw
            and n is not node
            and (not isinstance(n.ctx, ast.Load) or not _safe_use(n, parents, role))
        ):
            return
    return Carrier(role, raw)


def _collection(stmt, expr, raw, sequence):
    if isinstance(stmt, ir.IRAllocObj):
        if (
            sequence
            and isinstance(expr, (ast.Tuple, ast.List))
            and stmt.alloc_kind in ("list", "tuple")
        ):
            if len(expr.elts) != len(stmt.elem_vars) or any(
                isinstance(x, ast.Starred) for x in expr.elts
            ):
                return
            if len(expr.elts) <= _MAX_SPREAD:
                return Carrier("literal", raw, len(expr.elts))
        if not sequence and isinstance(expr, ast.Dict) and stmt.alloc_kind == "dict":
            if len(expr.keys) != len(stmt.key_vars) or len(expr.keys) > _MAX_SPREAD:
                return
            if not all(
                isinstance(x, ast.Constant) and type(x.value) is str and x.value.isidentifier()
                for x in expr.keys
            ):
                return
            keys = tuple(x.value for x in expr.keys)
            if len(keys) == len(set(keys)):
                return Carrier("literal", raw, keys=keys)
        return


def _literal(w, u, expr, raw, sequence):
    stmt = w.single(u, raw)
    if not stmt or _span(stmt) != _span(expr) or stmt.stmt_id in u.compiler_only_dispatch_ids:
        return
    if isinstance(stmt, ir.IRAllocObj):
        return _collection(stmt, expr, raw, sequence)
    if (
        not isinstance(stmt, ir.IRCallStmt)
        or not isinstance(expr, ast.Call)
        or not isinstance(expr.func, ast.Name)
    ):
        return
    name = expr.func.id
    if name != stmt.func_var or not _pristine(w, u, name):
        return
    if sequence and name in ("list", "tuple") and not expr.args and not expr.keywords:
        return Carrier("literal", raw)
    if not sequence and name == "dict" and not expr.args and len(expr.keywords) <= _MAX_SPREAD:
        keys = tuple(k.arg for k in expr.keywords)
        if None not in keys and len(keys) == len(set(keys)):
            return Carrier("literal", raw, keys=keys)


def _syntax(w, site):
    u, st = site.host, site.call
    source = w.member(site.owner, u.qualname.rpartition(".")[2])
    if not source or source.scope is not u or source.binding != "method":
        return
    fn = w.lens.defs[u.qualname].node
    found = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _span(n) == _span(st)]
    if len(found) != 1:
        return
    expr = found[0]
    if len(expr.args) != len(st.pos_args) or len(expr.keywords) != len(st.kw_args):
        return
    stars = []
    maps = []
    for a, (name, starred) in zip(expr.args, st.pos_args, strict=True):
        if isinstance(a, ast.Starred) != starred:
            return
        if starred:
            stars.append((a.value, name))
    for k, (key, name) in zip(expr.keywords, st.kw_args, strict=True):
        if k.arg != key:
            return
        if key is None:
            maps.append((k.value, name))
    if len(stars) > 1 or len(maps) > 1 or not (stars or maps):
        return
    if stars and maps and stars[0][1] == maps[0][1]:
        return
    return source, fn, stars, maps


def _principal(node, fn, parents):
    while parents.get(node) is not fn:
        node = parents.get(node)
        if node is None:
            return None
    return node if node in fn.body else None


def _identity(test, raw, predicate):
    return (
        isinstance(test, ast.Compare)
        and isinstance(test.left, ast.Name)
        and test.left.id == raw
        and len(test.ops) == len(test.comparators) == 1
        and isinstance(test.ops[0], predicate)
        and isinstance(test.comparators[0], ast.Constant)
        and test.comparators[0].value is None
    )


def _tuple_normalizer(fn, head, raw, parents):
    refs = [n for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id == raw]
    stores = [n for n in refs if isinstance(n.ctx, ast.Store)]
    if len(stores) != 1 or len(refs) != 4:
        return
    assign = parents[stores[0]]
    if not isinstance(assign, ast.Assign) or assign not in fn.body[: fn.body.index(head)]:
        return
    if len(assign.targets) != 1 or assign.targets[0] is not stores[0]:
        return
    if any(
        not isinstance(s, ast.Expr) or not isinstance(s.value, ast.Constant)
        for s in fn.body[: fn.body.index(assign)]
    ):
        return
    expr = assign.value
    if not isinstance(expr, ast.IfExp) or not _identity(expr.test, raw, ast.Is):
        return
    if not isinstance(expr.body, ast.Tuple) or expr.body.elts:
        return
    if not isinstance(expr.orelse, ast.Name) or expr.orelse.id != raw:
        return
    return expr


def _default_tuple(w, u, fn, node, raw, sequence, parents):
    """x = () if x is None else x preserves an ordinary non-None tuple."""
    if not sequence or not isinstance(node, ast.Name) or node.id != raw:
        return
    sig = u.param_sig
    if not sig or raw not in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params):
        return
    if raw == family._first(u) or raw in dict(u.cell_bindings) or raw in u.free_vars:
        return
    head = _principal(node, fn, parents)
    if not isinstance(head, (ast.Expr, ast.Return, ast.Assign)):
        return
    expr = _tuple_normalizer(fn, head, raw, parents)
    if expr is None:
        return
    if any(
        isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id in ("locals", "vars", "exec", "eval")
        for n in ast.walk(fn)
    ):
        return
    bind = w.single(u, raw)
    if not isinstance(bind, ir.IRCopyVar) or _span(bind) != _span(expr):
        return
    if not any(isinstance(st, ir.IRJumpCond) and _span(st) == _span(expr) for st in u.stmts):
        return
    return Carrier("normalized", raw)


def _guard_and_key(w, u, fn, head):
    sig = u.param_sig
    before = [
        s
        for s in fn.body[: fn.body.index(head)]
        if not isinstance(s, ast.Expr) or not isinstance(s.value, ast.Constant)
    ]
    if len(before) != 1 or not isinstance(before[0], ast.If):
        return
    guard = before[0]
    if (
        guard.orelse
        or not isinstance(guard.test, ast.Compare)
        or not isinstance(guard.test.left, ast.Name)
    ):
        return
    key = guard.test.left.id
    if not _identity(guard.test, key, ast.IsNot):
        return
    if key == family._first(u) or key not in (
        *sig.posonly_params,
        *sig.pos_or_kw_params,
        *sig.kwonly_params,
    ):
        return
    if key in u.free_vars or key in dict(u.cell_bindings) or w.binding.get((u.scope_id, key)):
        return
    return guard, key


def _plain_update(fn, head, expr, node, raw, key, guard):
    for n in ast.walk(fn):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("exec", "eval", "vars", "locals")
        ):
            return False
        if isinstance(n, ast.Name) and n.id in (raw, key) and not isinstance(n.ctx, ast.Load):
            return False
    if any(isinstance(n, ast.Name) and n.id == raw and n is not node for n in ast.walk(head)):
        return False
    if not any(isinstance(n, ast.Name) and n.id == raw for n in ast.walk(guard)):
        return False
    if not all(isinstance(a, (ast.Constant, ast.Name)) for a in expr.args):
        return False
    return all(
        k.arg is None or isinstance(k.value, (ast.Constant, ast.Name)) for k in expr.keywords
    )


def _skip_update(w, u, fn, node, raw, sequence, parents):
    """A top-level optional hook can be bypassed by supplying None.

    Only the skipped branch may have observed or edited the fresh dict.
    This is a conditional shape proof, never a claim that a hook returned.
    """
    if sequence or not isinstance(node, ast.Name) or node.id != raw:
        return
    sig = u.param_sig
    if not sig or sig.kwarg_name != raw or raw in dict(u.cell_bindings):
        return
    if raw in u.free_vars or w.binding.get((u.scope_id, raw)):
        return
    expr = parents.get(parents.get(node))
    if not isinstance(expr, ast.Call) or any(isinstance(a, ast.Starred) for a in expr.args):
        return
    head = parents.get(expr)
    if not isinstance(head, (ast.Expr, ast.Return, ast.Assign)) or head not in fn.body:
        return
    if head.value is not expr:
        return
    bypass = _guard_and_key(w, u, fn, head)
    if not bypass:
        return
    guard, key = bypass
    if not _plain_update(fn, head, expr, node, raw, key, guard):
        return
    if not any(isinstance(st, ir.IRJumpCond) and _span(st) == _span(guard) for st in u.stmts):
        return
    return Carrier("bypass", raw)


def _payload(w, site):
    parsed = _syntax(w, site)
    if not parsed:
        return
    source, fn, stars, maps = parsed
    parents = {n: p for p in ast.walk(fn) for n in ast.iter_child_nodes(p)}
    carriers = []
    for sequence, parts in ((True, stars), (False, maps)):
        if not parts:
            carriers.append(Carrier("empty", ""))
            continue
        expr, raw = parts[0]
        value = _formal(w, site.host, fn, expr, raw, sequence, parents) or _literal(
            w, site.host, expr, raw, sequence
        )
        if not value:
            value = _default_tuple(w, site.host, fn, expr, raw, sequence, parents)
        if not value:
            value = _skip_update(w, site.host, fn, expr, raw, sequence, parents)
        if not value:
            return
        carriers.append(value)
    return Payload(source, site, *carriers)


def _witness(payload, m, count):
    """Check one finite pack length and one exact key set at both signatures."""
    site, source, seq, mapping = payload.site, payload.source, payload.seq, payload.mapping
    st = site.call
    ts = m.scope.param_sig
    if not ts or m.binding != "method":
        return
    target_pos = (*ts.posonly_params, *ts.pos_or_kw_params)
    fixed = sum(not packed for _, packed in st.pos_args)
    keys = tuple((k, v) for k, v in st.kw_args if k is not None)
    explicit = {k for k, _ in keys}
    if explicit.intersection(mapping.keys) or len(explicit) != len(keys):
        return
    default = {k for k, _ in ts.default_init_vars}
    if seq.kind in ("empty", "literal"):
        widths = (seq.amount,)
    else:
        top = min(_MAX_SPREAD, max(0, len(target_pos) - 1 - fixed))
        widths = range(top + 1)
    for size in widths:
        supplied = set(target_pos[: 1 + fixed + size])
        missing = (
            set((*target_pos, *ts.kwonly_params))
            - supplied
            - explicit
            - set(mapping.keys)
            - default
        )
        if missing and (
            mapping.kind in ("empty", "literal") or missing.intersection(ts.posonly_params)
        ):
            continue
        if len(missing) > _MAX_SPREAD:
            continue
        incoming = missing if mapping.kind in ("kwargs", "bypass") else set()
        if not family._incoming(source, size if seq.kind == "args" else 0, incoming, count):
            continue
        args = []
        for raw, star in st.pos_args:
            if star:
                args.extend([None] * size)
            else:
                args.append(raw)
        named = (*keys, *((k, None) for k in (*mapping.keys, *sorted(missing))))
        count["target_binder_attempts"] += 1
        plan = bind(m, st, None, (tuple(args), named), bound=True)
        if plan is None:
            continue
        return size, tuple(sorted((*mapping.keys, *missing)))


def _method(engine, chain, site, c, count):
    w = engine.world
    count["class_attempts"] += 1
    if not family._trusted_class(w, engine.ev, site, c):
        return
    m = family._method(chain, site, c)
    if not m or m.binding != "method":
        return
    q = m.scope.qualname
    if len(w.keys[q]) != 1 or q in w.lens.ambiguous or not chain.allow(q):
        return
    previous = family._shape(site, m, count)
    if previous and family._packed(engine, site, family.Alternative(c, m, 0, 0, previous), count):
        count["existing"] += 1
        return
    return m


def _eligible(engine, domain, site, count):
    w = engine.world
    if not site.packed or not family._safe_target(w, site):
        return
    count["packed"] += 1
    classes = domain.desc.get(site.owner, ())
    if len(classes) > _MAX_CLASSES:
        return
    payload = _payload(w, site)
    if not payload:
        count["unknown_carrier"] += 1
        return
    count["bounded"] += 1
    for c in classes:
        m = _method(engine, domain.chain, site, c, count)
        if not m:
            continue
        if (shape := _witness(payload, m, count)) is None:
            count["incompatible"] += 1
            continue
        reason = payload.seq.kind + "_" + payload.mapping.kind
        count["found"] += 1
        yield Result(c, m, shape, reason)


def _menus(engine, allowed, count):
    w = engine.world
    domain = family.Domain(w, engine.ev, allow=allowed)
    entries = {}
    for u in w.units.values():
        if u.kind is not ir.ScopeKind.FUNCTION or not allowed(u.qualname):
            continue
        host = family._host(w, u)
        if not host:
            continue
        for st in u.stmts:
            if st.stmt_id in engine.ev.closed:
                continue
            site = family._site(w, u, st, host)
            if not site or not site.packed:
                continue
            batch = tuple(_eligible(engine, domain, site, count))
            if not batch or len(batch) > _MAX_TARGETS:
                continue
            if len({family.norm(r.cls) for r in batch}) != len(batch):
                continue
            entries[site.key] = None if site.key in entries else (site, batch)
    for value in entries.values():
        if value is not None:
            yield value


def release(engine, chosen=None, *, allow=None):
    """Recompute bounded sites. Optional requests select actual class names."""
    started = process_time_ns()
    count = Counter()
    table = engine.table
    if table.stop:
        return count
    selected = None if chosen is None else family._requests(chosen, count)

    def allowed(q):
        return family._public(q) and (allow is None or allow(q))

    before = len(table.events)
    for index, (site, options) in enumerate(_menus(engine, allowed, count)):
        sid = site.call.stmt_id
        if sid in engine.ev.closed:
            continue
        names = None if selected is None else set(selected.get(site.key, ()))
        if names is not None and not names <= {family.norm(c.cls) for c in options}:
            count["off_domain"] += 1
            continue
        for item in options:
            if names is not None and family.norm(item.cls) not in names:
                continue
            m = item.target
            name = m.scope.qualname
            count["selected"] += 1
            if (sid, name) in engine.ev.exact or (sid, m.scope.scope_id) in table.events:
                count["covered"] += 1
                continue
            role = "carrier_super" if site.pivot else "carrier_self"
            steps = (Step(sid, "pack_" + item.reason, item.cls), Step(sid, role, name))
            origin = Origin(None, None, index if names is not None else None, steps)
            engine.transfers.record(site.host, site.call, m, Receiver(item.cls, None), origin, role)
            count["conditional"] += 1
            count[item.reason] += 1
    count["emitted"] = len(table.events) - before
    count["cpu_ns"] = process_time_ns() - started
    table.count.update({"carrier_" + k: v for k, v in count.items()})
    return count
