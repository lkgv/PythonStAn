"""Conditional implicit receiver demands extracted from signed IR.

A native value or a source label may nominate a class. Neither transfers
authority, even when the member and operation arity match. No slots change.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from time import process_time_ns
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.global_base.builtin_protocols_v31 import PROTOCOLS as _BUILTIN

_BINARY = MappingProxyType(
    {
        **{k.name: "__" + k.name.lower() + "__" for k in ops.BinOpKind},
        "BIT_OR": "__or__",
        "BIT_AND": "__and__",
        "BIT_XOR": "__xor__",
    }
)
_REFLECT = MappingProxyType(
    {
        "LT": "__gt__",
        "LE": "__ge__",
        "GT": "__lt__",
        "GE": "__le__",
        "EQ": "__eq__",
        "NE": "__ne__",
    }
)
_UNARY = MappingProxyType(
    {
        "NOT": ("__bool__", "__len__"),
        "TRUTH": ("__bool__", "__len__"),
        "USUB": ("__neg__",),
        "UADD": ("__pos__",),
        "INVERT": ("__invert__",),
        "ITER_INIT": ("__iter__",),
        "ITER_NEXT": ("__next__",),
        "AWAIT": ("__await__",),
    }
)


@dataclass(frozen=True, slots=True)
class Demand:
    stmt: object
    raw: str
    role: str
    name: str
    params: tuple
    fallback: str | None = None


def _zero(st, raw, role, names):
    for i, label in enumerate(names):
        yield Demand(st, raw, role, label, ((), ()), names[0] if i else None)


def _binary(st, left, right, *, augmented=False):
    k = st.op.name
    if k in ("IS", "IS_NOT"):
        return
    if k in ("IN", "NOT_IN"):
        yield Demand(st, right, "contains", "__contains__", ((left,), ()))
        return
    op = _BINARY[k]
    if augmented:
        yield Demand(st, left, "in_place", "__i" + op[2:], ((right,), ()))
    yield Demand(st, left, "left", op, ((right,), ()))
    reverse = _REFLECT.get(k, "__r" + op[2:])
    yield Demand(st, right, "reflected", reverse, ((left,), ()))


def _pristine(w, u, symbol):
    if symbol in u.local_vars or symbol in u.free_vars:
        return False
    if symbol in w.lens.imports.get(u.module_qualname, {}):
        return False
    mod = w.keys.get(u.module_qualname, ())
    if len(mod) != 1 or w.binding.get((mod[0].scope_id, symbol)):
        return False
    tree = w.lens.modules.get(u.module_qualname)
    if tree is None:
        return False
    return not any(
        isinstance(n, ast.ImportFrom) and any(alias.name == "*" for alias in n.names)
        for n in tree.body
    )


def _call(w, u, st):
    delete = st.subscript_delete
    if delete:
        yield Demand(st, delete.receiver_var, "delete", "__delitem__", ((delete.index_var,), ()))
        return
    if st.func_var.startswith("$opaque_") or st.generator_body is not None:
        return
    params = arguments(st)
    if params is None:
        return
    args, keys = params
    name = st.func_var
    if name in _BUILTIN and _pristine(w, u, name):
        if len(args) == 1 and not keys:
            yield from _zero(st, args[0], "builtin", _BUILTIN[name])
        return
    yield Demand(st, name, "callable", "__call__", params)


def _unary(st):
    names = _UNARY[st.op.name]
    if st.is_async_iteration:
        names = ("__aiter__",) if st.op is ops.UnaryOpKind.ITER_INIT else ("__anext__",)
    yield from _zero(st, st.operand_var, "unary", names)


def demands(w, u, st):
    if st.stmt_id in u.compiler_only_dispatch_ids:
        return
    if isinstance(st, ir.IRCallStmt):
        yield from _call(w, u, st)
    elif isinstance(st, ir.IRJumpCond) and st.raw_pred_kind == "truth":
        yield from _zero(st, st.cond_var, "truth", _UNARY["TRUTH"])
    elif isinstance(st, ops.IRBinOp):
        yield from _binary(st, st.left_var, st.right_var)
    elif isinstance(st, ops.IRAugAssign):
        yield from _binary(st, st.base_var, st.rhs_var, augmented=True)
    elif isinstance(st, ops.IRUnaryOp):
        yield from _unary(st)
    elif isinstance(st, ir.IRLoadSubscr):
        yield Demand(st, st.base_var, "item", "__getitem__", ((st.index_var,), ()))
    elif isinstance(st, ir.IRStoreSubscr):
        yield Demand(st, st.base_var, "assign", "__setitem__", ((st.index_var, st.value_var), ()))
    elif isinstance(st, ops.IRUnpackSeq):
        yield from _zero(st, st.source_var, "unpack", ("__iter__",))


@dataclass(frozen=True, slots=True)
class Candidate:
    cls: str
    member: object
    reason: str


def _name(q):
    return "".join(ch for ch in q.lower() if ch.isalnum())


def _source_name(w, u, raw):
    sig = u.param_sig
    if sig and raw in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params):
        return raw
    st = w.single(u, raw)
    if isinstance(st, ir.IRLoadAttr):
        return st.attr_name
    if isinstance(st, ir.IRCopyVar) or (st is None and raw in u.local_vars):
        return raw
    return ""


def _operand_facts(engine, u, d):
    place = var(u.scope_id, d.raw)
    for slot in engine.ev.anchors.get(place, ()):
        yield slot[2], "native"
    for v, o in engine.table.values.get(place, {}).items():
        if v.form != "instance" or v.ident is None or o.anchor is None or o.request is not None:
            continue
        if engine.ev.allocations.get((o.allocation, v.cls)) == v.ident:
            # This is only a proposal cue. No copied identity enters the event.
            yield v.cls, "transfer"


def _host_alternatives(domain, u, owner):
    chain = domain.chain
    label = u.qualname.rpartition(".")[2]
    family_classes = domain.desc.get(owner, ())
    if len(family_classes) > 256:
        return
    for c in family_classes:
        method = chain.member(c, label)
        if method and method.scope is u:
            yield c, "lexical" if c == owner else "inherited"


def _genuine_call(d, calls):
    if not isinstance(d.stmt, ir.IRCallStmt) or d.role == "delete":
        return True
    forms = calls.get(_span(d.stmt), ())
    if len(forms) != 1:
        return False
    fn = forms[0].func
    if d.role == "builtin":
        return isinstance(fn, ast.Name) and fn.id == d.stmt.func_var
    return True


def _present_key(engine, u, d):
    return (
        d.stmt.stmt_id not in engine.ev.closed
        and d.stmt.stmt_id not in u.compiler_only_dispatch_ids
    )


class Routes:
    """Resolve only declarations and arities. Keep open ports untouched."""

    def __init__(self, engine, allow):
        self.engine = engine
        self.world = engine.world
        self.allowed = allow
        self.domain = family.Domain(self.world, engine.ev, allow=allow)
        self.count = Counter()
        self.named = defaultdict(list)
        self.dispatched = set()
        for c in sorted(self.world.classes):
            if self.allowed(c):
                key = _name(c.rpartition(".")[2])
                if len(key) >= 3:
                    self.named[key].append(c)

    def _nominal(self, u, d):
        if d.role in ("callable", "truth"):
            return
        text = _name(_source_name(self.world, u, d.raw))
        values = self.named.get(text, ())
        if not 1 <= len(values) <= 8:
            return
        for c in values:
            if d.name in self.world.index.writes.get(c, ()):
                yield c, "label"

    def _evidence(self, u, d, header, nominal):
        yield from _operand_facts(self.engine, u, d)
        if var(u.scope_id, d.raw) in self.engine.ev.known:
            return
        if header and d.raw == header[0]:
            yield from _host_alternatives(self.domain, u, header[1])
        elif nominal:
            yield from self._nominal(u, d)

    def _check(self, d, c):
        if c not in self.world.classes or not self.allowed(c):
            return
        chain = self.domain.chain
        if d.fallback and any(
            d.fallback in self.world.index.writes.get(b, ()) for b in chain.local_order(c)
        ):
            return
        m = chain.member(c, d.name)
        if not m or m.binding not in ("method", "staticmethod", "classmethod"):
            return
        q = m.scope.qualname
        if not self.allowed(q) or q in self.world.lens.ambiguous or len(self.world.keys[q]) != 1:
            return
        self.count["binders"] += 1
        if bind(m, d.stmt, None, d.params, bound=m.binding != "staticmethod") is None:
            self.count["binding_failed"] += 1
            return
        return m

    def _offer(self, u, d, header, nominal):
        unique = {}
        for c, why in self._evidence(u, d, header, nominal):
            unique.setdefault(c, why)
        for c in sorted(unique):
            self.count["attempted"] += 1
            member = self._check(d, c)
            if not member:
                self.count["refused"] += 1
                continue
            yield Candidate(c, member, unique[c])

    def _possible(self, u, nominal):
        fn = self.world.lens.defs.get(u.qualname)
        if not fn or not isinstance(fn.node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return
        header = family._host(self.world, u)
        calls = defaultdict(list)
        for n in ast.walk(fn.node):
            if isinstance(n, ast.Call):
                calls[_span(n)].append(n)
        for st in u.stmts:
            if st.stmt_id in self.engine.ev.closed:
                continue
            for d in demands(self.world, u, st):
                if not _genuine_call(d, calls):
                    continue
                self.count["operands"] += 1
                for item in self._offer(u, d, header, nominal):
                    yield d, item

    def proposals(self, *, nominal=False):
        for u in self.world.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION or not self.allowed(u.qualname):
                continue
            if len(self.world.keys[u.qualname]) != 1 or u.qualname in self.world.lens.ambiguous:
                continue
            for d, item in self._possible(u, nominal):
                yield u, d, item

    def record(self, u, d, item):
        if not _present_key(self.engine, u, d):
            return
        site = d.stmt.stmt_id
        member = item.member
        target = member.scope.qualname
        key = site, member.scope.scope_id
        if (site, target) in self.engine.ev.exact or key in self.dispatched:
            self.count["covered"] += 1
            return
        cls = item.cls
        value = Receiver(cls, None)
        start = Step(site, "protocol_" + item.reason, cls)
        proof = Origin(None, None, None, (start,))
        form = "protocol_" + d.role
        proof = proof.next(site, form, target)
        self.engine.transfers.record(u, d.stmt, member, value, proof, form)
        self.count["conditional"] += 1
        self.count[item.reason] += 1


def release(engine, *, nominal=False, allow=None):
    """Terminal deterministic supplement. The nominal arm is an optional static control."""
    start = process_time_ns()
    permitted = family._public if allow is None else lambda q: family._public(q) and allow(q)
    route = Routes(engine, permitted)
    route.dispatched = set(engine.table.events)
    if not engine.table.stop:
        order = {"native": 0, "transfer": 1, "lexical": 2, "inherited": 3, "label": 4}
        offers = {}
        for u, d, item in route.proposals(nominal=nominal):
            key = d.stmt.stmt_id, item.member.scope.scope_id
            rank = (
                order[item.reason],
                item.cls,
            )
            if key not in offers or rank < offers[key][0]:
                offers[key] = (rank, u, d, item)
        for _, u, d, item in offers.values():
            route.record(u, d, item)
    route.count["emitted"] = len(engine.table.events) - len(route.dispatched)
    route.count["cpu_ns"] = process_time_ns() - start
    engine.table.count.update({"protocol_" + k: v for k, v in route.count.items()})
    return route.count
