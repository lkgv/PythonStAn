"""Local conditional access through a supplied dictionary or transparent proxy.

An accepted H receipt proves the hook at the lookup under a nominal input
hypothesis. Supplier addresses constrain the hypothesis; they never create a
cross-frame assignment, a guaranteed key, or a unique receiver.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.receiver_supply import (
    Index,
    Supply,
    positional,
    unshadowed,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q


@dataclass(frozen=True, slots=True)
class Offer:
    host: str
    span: tuple
    who: str
    key: str
    mode: str
    supply: Supply
    site: int
    origin: int
    proof: str
    endpoint: int

    def query(self):
        return Q(
            self.host,
            K.FALLBACK_EVENT,
            ".".join(map(str, self.span)),
            (norm(self.supply.cls), self.proof),
        )


def _simple(u, w, st, name, actual):
    if name == actual:
        return True
    copy = w.single(u, actual)
    if not isinstance(copy, ir.IRCopyVar) or copy.source != name:
        return False
    from pythonstan.tcb_core.gates.ordered_property_v31 import precedes

    return precedes(u, copy, st)


def _formal(w, u, role):
    # Require an unchanged formal or a lexical capture thereof.
    while u and u.kind is ir.ScopeKind.FUNCTION:
        require(not w.binding.get((u.scope_id, role)), "reassigned")
        sig = u.param_sig
        if sig and role in (*positional(u), *sig.kwonly_params):
            owner = w.units.get(u.parent_scope_id)
            if owner and owner.kind is ir.ScopeKind.CLASS:
                require(not positional(u) or positional(u)[0] != role, "self")
            return u.scope_id
        require(role in u.free_vars and role not in u.local_vars, "not-parameter")
        u = w.units.get(u.parent_scope_id)
    raise Refused("scope")


def _built_in(index, u, st):
    require(
        len(st.pos_args) in (2, 3) and not st.kw_args and not any(s for _, s in st.pos_args), "call"
    )
    n = index.expression(u, st, ast.Call)
    require(
        unshadowed(index.w, u, "getattr")
        and isinstance(n.func, ast.Name)
        and n.func.id == "getattr",
        "name",
    )
    require(
        len(n.args) == len(st.pos_args)
        and isinstance(n.args[0], ast.Name)
        and isinstance(n.args[1], ast.Constant)
        and type(n.args[1].value) is str,
        "literal",
    )
    who = n.args[0].id
    key = n.args[1].value
    require(_simple(u, index.w, st, who, st.pos_args[0][0]), "operand")
    lit = index.w.single(u, st.pos_args[1][0])
    require(
        isinstance(lit, ir.IRAssignConst) and lit.lit_val == key and _span(lit) == _span(n.args[1]),
        "key",
    )
    return who, key, "literal"


def operand(index, u, st):
    if isinstance(st, ir.IRCallStmt) and st.func_var == "getattr":
        return _built_in(index, u, st)
    require(isinstance(st, ir.IRLoadAttr), "operation")
    n = index.expression(u, st, ast.Attribute)
    require(
        isinstance(n.ctx, ast.Load)
        and isinstance(n.value, ast.Name)
        and n.value.id == st.base_var
        and n.attr == st.attr_name,
        "operand",
    )
    return st.base_var, st.attr_name, "load"


def _proof(index, u, st, supplier, role, key, mode):
    def position(s):
        owner, head = index.w.layout[s]
        return norm(owner.qualname), type(head).__name__, _span(head)

    x = supplier
    shape = (
        x.channel,
        norm(x.cls),
        role,
        key,
        mode,
        x.keys,
        norm(x.getter),
        norm(x.resolver),
        position(x.source),
        position(x.layout),
        position(x.lookup),
        position(x.ret),
        position(st.stmt_id),
    )
    return sha256(dumps(shape, separators=(",", ":")).encode()).hexdigest()


def _validate(index, u, st, role, key, mode, supply, origin):
    w = index.w
    require(key.isidentifier() and len(key) <= 256 and key not in vars(object), "builtin")
    if supply.channel == "mapping":
        require(key in supply.keys and key not in vars(dict), "not-in-layout")
    for owner in w.order(supply.cls):
        require(
            key not in w.index.writes.get(owner, ())
            and not w.binding.get((w.classes[owner].scope_id, key)),
            "bound",
        )
    gate = w.member(supply.cls, "__getattr__")
    require(gate and gate.scope.qualname == supply.getter, "getter")
    index.stats["binds"] += 1
    require(bind(gate, st, None, ((key,), ())) is not None, "signature")
    proof = _proof(index, u, st, supply, role, key, mode)
    return Offer(
        norm(u.qualname),
        _span(st),
        role,
        key,
        mode,
        supply,
        st.stmt_id,
        origin,
        proof,
        gate.scope.scope_id,
    )


def _at(index, u, st):
    w = index.w
    require(
        symbol(u.qualname) and len(w.keys[u.qualname]) == 1 and u.qualname not in w.lens.ambiguous,
        "host",
    )
    role, key, mode = operand(index, u, st)
    require(role in index.menus, "role")
    origin = _formal(w, u, role)
    for supply in index.menus[role]:
        try:
            yield _validate(index, u, st, role, key, mode, supply, origin)
        except Refused as err:
            index.stats["invalid_" + str(err)] += 1


def candidates(w, count=None, focus=None):
    count = count if count is not None else Counter()
    index = Index(w, count).populate()
    if not index.menus:
        return
    for u, st in w.layout.values():
        if u.kind is not ir.ScopeKind.FUNCTION or st.stmt_id in u.compiler_only_dispatch_ids:
            continue
        relevant = (isinstance(st, ir.IRLoadAttr) and st.base_var in index.menus) or (
            isinstance(st, ir.IRCallStmt) and st.func_var == "getattr"
        )
        if not relevant or (focus is not None and (norm(u.qualname), _span(st)) not in focus):
            continue
        count["inspected"] += 1
        try:
            yield from _at(index, u, st)
        except Refused as err:
            count["skip_" + str(err)] += 1


def _commit(engine, r, idx):
    ev = engine.ev
    w = engine.world
    host, st = w.layout[r.site]
    require(r.site not in ev.closed, "closed")
    for scope in (host.scope_id, r.origin):
        require(var(scope, r.who) not in ev.known, "closed-operand")
    target = w.units[r.endpoint]
    slot = r.site, r.endpoint
    if slot in engine.table.events or (r.site, target.qualname) in ev.exact:
        return "covered"
    x = r.supply
    steps = (
        Step(x.source, "candidate-supply", x.cls),
        Step(x.layout, "role", r.who),
        Step(r.site, "open-input", r.who),
        Step(r.site, "hook-bind", x.getter),
        Step(x.lookup, x.channel, x.resolver or r.key),
        Step(x.ret, "return", x.getter),
    )
    why = Origin(None, None, idx, steps)
    event = Event(
        r.site, host.scope_id, r.endpoint, "open_" + x.channel, Receiver(x.cls, None), why
    )
    require(
        not event.exact and event.proof.anchor is None and event.receiver.ident is None, "authority"
    )
    engine.table.events[slot] = event
    return "accepted"


def release(engine, plan):
    selections = [(i, q) for i, q in enumerate(plan.queries) if q.kind is K.FALLBACK_EVENT]
    if not selections:
        return
    t = process_time_ns()
    count = Counter(attempts=len(selections))
    wanted = set()
    for _, q in selections:
        try:
            wanted.add((q.scope, numbers(q.subject)))
        except Refused:
            continue
    catalog = defaultdict(list)
    for row in candidates(engine.world, count, wanted):
        catalog[row.query()].append(row)
    seen = set()
    for i, q in selections:
        try:
            require(q not in seen, "duplicate")
            seen.add(q)
            require(len(catalog.get(q, ())) == 1, "address")
            status = _commit(engine, catalog[q][0], i)
        except Refused as e:
            count["refused"] += 1
            count["veto_" + str(e)] += 1
        else:
            count[status] += 1
    count["cpu_ns"] = process_time_ns() - t
    engine.table.count.update({"forwarding_" + k: v for k, v in count.items()})
