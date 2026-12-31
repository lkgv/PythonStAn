"""Joint elimination of proposed project-class normal-return sets.

Each reachable return is a checked allocation or a call to another survivor.
Recursive cycles require actual constructor roots. A proposal never supplies an atom.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates import proof_calls_v31 as calls
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require, statements
from pythonstan.tcb_core.gates.value_origins_v31 import _ordinary_init
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind as Kind


def _condition(test):
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        test = test.operand
    return isinstance(test, (ast.Name, ast.Constant))


def _term(expr, exits):
    if isinstance(expr, ast.IfExp):
        require(_condition(expr.test))
        _term(expr.body, exits)
        _term(expr.orelse, exits)
    else:
        require(isinstance(expr, ast.Call))
        exits.append(expr)


def _outputs(body, exits):
    """True precisely when this checked block cannot fall through."""
    for st in body:
        if isinstance(st, ast.Raise):
            return True
        if isinstance(st, ast.Return):
            _term(st.value, exits)
            return True
        require(isinstance(st, ast.If) and _condition(st.test))
        left = _outputs(st.body, exits)
        right = _outputs(st.orelse, exits)
        if left and right:
            return True
    return False


def _ordinary(ctx, cls, st):
    order = ck.linear_ancestry(ctx, cls)
    require(order)
    initializer = None
    for qualified in order:
        u = ctx.signed(qualified)
        require("__init_subclass__" not in u.local_vars and _ordinary_init(ctx, u))
        if initializer is None:
            initializer = ctx.s._descriptors.direct(qualified, "__init__")
    if initializer is None:
        require(not st.pos_args and not st.kw_args)
    else:
        require(calls.compatible(initializer.target.param_sig, st, True))


def _allocation(ctx, st, cls, watch):
    _ordinary(ctx, cls, st)
    slot = ctx.anchor(st)
    require(slot is not None)
    facts = ctx.read(slot, watch)
    require(len(facts.v_exact) == 1 and not facts.v_heur)
    ident = ids.AtomId(next(iter(facts.v_exact)))
    desc = ctx.slots.get_atom(ident)
    require(desc.kind is ids.AtomKind.INSTANCE and desc.class_qualname == cls)
    require(desc.alloc_stmt_id == st.stmt_id)
    return ident


@dataclass
class Candidate:
    names: frozenset[str]
    deps: set = field(default_factory=set)
    roots: dict = field(default_factory=dict)
    watch: dict = field(default_factory=dict)

    def cover(self, ctx, u, node):
        call = ctx.statement(u, _span(node), ir.IRCallStmt)
        require(call is not None)
        atom = ctx.callee(call, self.watch)
        require(atom is not None)
        if atom.kind is ids.AtomKind.CLASS:
            cls = atom.qualname
            ident = _allocation(ctx, call, cls, self.watch)
            self.roots[ident] = cls
        else:
            other = calls.procedure(ctx, call, self.watch)
            require(other is not None)
            self.deps.add(other.qualname)

    def compatible(self, pool):
        return all(name in pool and pool[name].names <= self.names for name in self.deps)

    def close(self, pool):
        pending = list(self.deps)
        seen = set()
        while pending:
            q = pending.pop()
            if q in seen:
                continue
            seen.add(q)
            self.roots.update(pool[q].roots)
            self.watch.update(pool[q].watch)
            pending.extend(pool[q].deps - seen)
        return bool(self.roots) and ck.accepts(tuple(self.names), set(self.roots.values()))

    def value(self, ctx):
        result = Value.bottom()
        for atom in sorted(self.roots):
            result = result.join(Value.from_exact_atom(atom), ctx.s._norm)
        return result


def _derive(ctx, u, query):
    node = ck.source(ctx, u)
    require(isinstance(node, ast.FunctionDef) and not node.decorator_list)
    require(u.scope_id not in ctx.s._suspending and not u.free_vars and not u.cell_vars)
    require(not ck.dynamic_writes(ctx, {u.module_qualname}))
    require(1 <= len(query.members) <= 5 and query.subject in ("return", "ret"))
    exits = []
    require(_outputs(statements(node), exits) and 0 < len(exits) <= 64)
    result = Candidate(frozenset(q.removeprefix("src.") for q in query.members))
    for expr in exits:
        result.cover(ctx, u, expr)
    return result


def _pool(ctx):
    candidates = {}
    invalid = set()
    for unit, query in ck.requested(ctx, Kind.ENVELOPE):
        name = unit.qualname
        try:
            trial = _derive(ctx, unit, query)
            if candidates.setdefault(name, trial) != trial:
                invalid.add(name)
        except (Refused, RecursionError):
            invalid.add(name)
    for q in invalid:
        candidates.pop(q, None)
    return candidates


def joint(ctx):
    pool = _pool(ctx)
    if not pool:
        return {}
    ctx.count("envelopes_formed", len(pool))
    while pool:
        ctx.count("envelope_rounds")
        dropped = {q for q, row in pool.items() if not row.compatible(pool)}
        if not dropped:
            dropped = {q for q, row in pool.items() if not row.close(pool)}
        if not dropped:
            break
        for q in dropped:
            del pool[q]
    ctx.count("envelopes_checked", len(pool))
    return pool


def writes(ctx):
    pool = joint(ctx)
    for u, st, target, watch in calls.sites(ctx, pool):
        row = pool[target.qualname]
        watch.update(row.watch)
        effect = ck.positive(ctx, u, Kind.ENVELOPE.value, st, row.value(ctx), watch, narrow=True)
        if effect is not None:
            yield effect
