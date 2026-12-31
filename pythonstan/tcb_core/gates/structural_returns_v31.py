"""Zero-token return shapes, tuple fields and fresh dictionary selector writeback."""
from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import claims_v31 as claims, houdini_v31, registry_v31
from pythonstan.tcb_core.gates import tuple_results_v31 as tuples
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex, Unit, Watch, _span
from pythonstan.tcb_core.gates.value_origins_v31 import callable_body, expression, only_read, read_const
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def _structural(ctx: ProofIndex):
    proposals = []
    for q, fn in sorted(ctx.lens.defs.items()):
        n = fn.node
        if not n.body or not isinstance(n.body[-1], ast.Return):
            continue
        if fn.node.decorator_list or ctx.signed(q) is None:
            continue
        found = {("outer", kind) for kind in claims.CONTAINERS}
        for nd in members(n):
            if isinstance(nd, ast.Dict):
                found.update(claims.direct_facts(nd))
        proposals.extend(claims.Claim(q, 0, claims.RET, fact) for fact in sorted(found))
    proof = houdini_v31.joint(ctx.lens, proposals)
    ctx.count("structural_queries", len(proposals))
    ctx.count("houdini_kept", len(proof.survivors))
    ctx.count("houdini_rounds", proof.rounds)
    return proof.survivors


def _fresh_map(ctx, q):
    try:
        return registry_v31.derive(ctx.lens, q)
    except (registry_v31.OutsideFragment, RecursionError):
        return None


def _pair(ctx, fn):
    if not isinstance(fn.node, ast.FunctionDef) or fn.node.decorator_list:
        return None
    body = tuples.Body(fn.module, fn.name[len(fn.module)+1:], fn.node.lineno, ctx.lens.digest)
    try:
        return tuples._derive(body, fn.node, ())
    except (tuples.Refused, RecursionError):
        return None


def _component(row, key):
    fields = [entry.site for entry in row.entries if entry.key == key]
    return fields[-1] if fields else None


def _positions(summary, key):
    if isinstance(summary, tuples.Certificate) and type(key) is int:
        if -summary.width <= key < summary.width:
            return {row.fields[key].expression for row in summary.rows}
    if isinstance(summary, registry_v31.Certificate) and type(key) is str:
        return {_component(case, key) for case in summary.cases}
    return set()


class StructuralReturns:
    """Keep source spans and the checked normal-return relationship together."""
    def __init__(self, ctx: ProofIndex):
        self.ctx = ctx
        self.outer = defaultdict(set)
        self.maps = {}
        self.pairs = {}
        for claim in _structural(ctx):
            if claim.fact[0] == "outer":
                self.outer[claim.scope].add(claim.fact[1])
        self._derive()

    def _derive(self):
        for q, fn in self.ctx.lens.defs.items():
            if self.ctx.signed(q) is None or not isinstance(fn.node, ast.FunctionDef):
                continue
            if not fn.node.body or fn.node.decorator_list:
                continue
            tail = fn.node.body[-1]
            if not isinstance(tail, ast.Return):
                continue
            if isinstance(tail.value, (ast.Dict, ast.Name)):
                if cert := _fresh_map(self.ctx, q):
                    self.maps[q] = cert
            if isinstance(tail.value, (ast.Tuple, ast.Name)):
                if pair := _pair(self.ctx, fn):
                    self.pairs[q] = pair
        self.ctx.count("outer_summaries", len(self.outer))
        self.ctx.count("map_summaries", len(self.maps))
        self.ctx.count("tuple_summaries", len(self.pairs))

    def _fields(self, unit: Unit, key, watch: Watch):
        q = unit.qualname
        cert = self.maps.get(q) if type(key) is str else self.pairs.get(q)
        positions = _positions(cert, key)
        if not positions or None in positions:
            return None
        table = defaultdict(list)
        for node in members(self.ctx.lens.defs[q].node):
            if isinstance(node, ast.expr):
                table[_span(node)].append(node)
        value = Value.bottom()
        for pos in sorted(positions):
            if len(table[pos]) != 1:
                return None
            part = expression(self.ctx, unit, table[pos][0], watch)
            if part is None:
                return None
            value = value.join(part, self.ctx.s._norm)
        return value

    def lookup(self, u: Unit, use: ir.IRLoadSubscr):
        if self.ctx.signed(u.qualname) is not u:
            return None
        call = self.ctx.single(u, use.base_var, use.stmt_id)
        if not isinstance(call, ir.IRCallStmt) or not only_read(self.ctx, u, use.base_var, use):
            return None
        watch = {}
        unit = callable_body(self.ctx, call, watch)
        key = read_const(self.ctx, u, use.index_var, watch)
        if unit is None or type(key) not in (int, str):
            return None
        val = self._fields(unit, key, watch)
        if val is None:
            return None
        kind = "TupleElements" if type(key) is int else "DictKeyMap"
        return self.ctx.commit_at(kind, use, val, watch, narrow=True)

    def _return(self, q: str):
        unit = self.ctx.signed(q)
        if not unit or unit.scope_id in self.ctx.s._suspending:
            return None
        exits = [st for st in unit.stmts if isinstance(st, ir.IRReturnStmt)]
        if len(exits) != 1 or not exits[0].value_var:
            return None
        watch = {}
        slot = self.ctx.source(unit, exits[0].value_var)
        value = self.ctx.read(slot, watch)
        if not value.v_exact or not value.is_closed_exact() or value.v_heur:
            return None
        return self._outer_value(q, unit, value, watch)

    def _outer_value(self, q, unit, value, watch):
        for atom in value.v_exact:
            d = self.ctx.slots.get_atom(ids.AtomId(atom))
            if d.kind is not ids.AtomKind.INSTANCE or not d.class_qualname:
                return None
            if d.class_qualname.removeprefix("builtins.") not in self.outer[q]:
                return None
        dst = ids.SlotDescriptor(ids.SlotKind.RET, unit.scope_id, "return")
        return Write("NormalOuter", self.ctx.slots.intern_slot(dst), value, tuple(watch.items()))

    def writes(self):
        for q in sorted(self.outer):
            if effect := self._return(q):
                yield effect
        for u, st in self.ctx.by_stmt.values():
            if isinstance(st, ir.IRLoadSubscr) and (effect := self.lookup(u, st)):
                yield effect
