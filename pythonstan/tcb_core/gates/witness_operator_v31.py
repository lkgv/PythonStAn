"""Metered physical dispatch from a fresh operand to a real method call.

An untrusted permutation chooses which source sites enter the verifier.
Neither the permutation nor the conditional search has authority. Only the
inner IRCallStmt is recorded. No argument, return, body or closure is changed.
"""
from __future__ import annotations

import ast
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, replace
from time import perf_counter_ns, process_time_ns
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import operator_guard_v31 as guards, operator_support_v31 as support
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.registry_guard_v31 import Refused, name, require, single
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_protocol_v31 import _BINARY
from pythonstan.tcb_core.gates.witness_reaching_v31 import Authority, limited
from pythonstan.tcb_core.gates.witness_registry_v31 import body
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var

_BIN = MappingProxyType({
    ast.Add: "ADD", ast.Sub: "SUB", ast.Mult: "MUL", ast.Pow: "POW", ast.Div: "TRUEDIV",
    ast.FloorDiv: "FLOORDIV", ast.Mod: "MOD", ast.MatMult: "MATMUL", ast.LShift: "LSHIFT",
    ast.RShift: "RSHIFT", ast.BitXor: "BIT_XOR", ast.BitAnd: "BIT_AND", ast.BitOr: "BIT_OR",
    ast.Lt: "LT", ast.LtE: "LE", ast.Gt: "GT", ast.GtE: "GE", ast.Eq: "EQ", ast.NotEq: "NE",
})
_UNARY = MappingProxyType({
    ast.UAdd: ("UADD", "__pos__"),
    ast.USub: ("USUB", "__neg__"),
    ast.Invert: ("INVERT", "__invert__"),
})
_UNARY_NAMES = MappingProxyType(dict(_UNARY.values()))


@dataclass(frozen=True, slots=True)
class Candidate:
    site: int
    allocation: int
    cls: str
    token: int
    operation: str
    left: str
    right: str | None
    copy: int | None


def _physical(ev, unit, raw, start):
    return [(token, cls) for _, token, cls, site in ev.anchors.get(var(unit.scope_id, raw), ())
            if site == start and ev.allocations.get((start, cls)) == token]


def _role(st):
    if isinstance(st, ops.IRUnaryOp) and st.op.name in _UNARY_NAMES:
        return _UNARY_NAMES[st.op.name], st.operand_var, None
    if isinstance(st, (ops.IRBinOp, ops.IRAugAssign)) and st.op.name in _BIN.values():
        if isinstance(st, ops.IRBinOp):
            return _BINARY[st.op.name], st.left_var, st.right_var
        return _BINARY[st.op.name], st.base_var, st.rhs_var
    return None


def _candidate(w, ev, counts, unit, st, writer, role, copy):
    counts["operator_lexical"] += 1
    op, left, right = role
    choices = _physical(ev, unit, left, writer.stmt_id)
    if len(choices) != 1:
        return
    counts["operator_physical"] += 1
    token, cls = choices[0]
    if cls in w.classes and op in w.index.writes.get(cls, ()):
        return Candidate(st.stmt_id, writer.stmt_id, cls, token, op, left, right, copy)


def _operand_writer(unit, st, left, previous):
    writer = previous(unit, left, st.stmt_id)
    if not isinstance(st, ops.IRAugAssign):
        return writer, None
    if isinstance(writer, ir.IRCopyVar) and writer.source == st.target:
        return previous(unit, st.target, writer.stmt_id), writer.stmt_id
    return None, None


def discover(w, ev, counts):
    """Linear signed-IR menu. Preserve every direct operator opportunity, including losers."""
    candidates = {}
    writers = {}

    def previous(unit, label, before):
        key = unit.scope_id, label
        rows = w.binding.get(key, ())
        if not rows:
            return None
        if len(rows) == 1:
            return rows[0] if rows[0].stmt_id < before else None
        if key not in writers:
            counts["operator_writer_rows"] += len(rows)
            writers[key] = sorted(rows, key=lambda item: item.stmt_id)
        at = bisect_left(writers[key], before, key=lambda item: item.stmt_id)
        return writers[key][at - 1] if at else None

    for unit in w.units.values():
        if unit.kind not in (ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE):
            continue
        counts["operator_statements"] += len(unit.stmts)
        for st in unit.stmts:
            if not isinstance(st, (ops.IRBinOp, ops.IRAugAssign, ops.IRUnaryOp)):
                continue
            role = _role(st)
            if role:
                counts["operator_roots"] += 1
                writer, copy = _operand_writer(unit, st, role[1], previous)
                if isinstance(writer, ir.IRCallStmt):
                    candidate = _candidate(w, ev, counts, unit, st, writer, role, copy)
                    if candidate:
                        candidates[st.stmt_id] = candidate
    counts["operator_menu"] += len(candidates)
    return candidates


def order(menu, priority):
    ranks = {site: pos for pos, site in enumerate(priority)}
    return sorted(menu, key=lambda i: (ranks.get(i, len(ranks)), i))


class Check:
    """All memoization is local. Publication replays each successful certificate."""

    def __init__(self, w, ev, reader):
        self.w = w
        self.ev = ev
        self.reader = reader
        self.count = reader.counts
        self.auth = Authority(w, ev, reader)
        self.units = {}
        self.modules = {}
        self.classes = {}
        self.aliases = {}

    def nodes(self, mod):
        if mod not in self.modules:
            tree = self.w.lens.modules.get(mod)
            require(tree, "missing_module")
            self.modules[mod] = tuple(ast.walk(tree))
            self.count["operator_ast_rows"] += len(self.modules[mod])
        return self.modules[mod]

    def index(self, unit):
        if unit.scope_id not in self.units:
            tree = self.w.lens.modules.get(unit.qualname)
            if unit.kind is not ir.ScopeKind.MODULE:
                rec = self.w.lens.defs.get(unit.qualname)
                tree = rec.node if rec else None
            require(tree, "source")
            source, ir_at, previous = defaultdict(list), defaultdict(list), {}
            for node in ast.walk(tree):
                self.count["operator_ast_rows"] += 1
                if isinstance(node, (ast.BinOp, ast.Compare, ast.AugAssign, ast.UnaryOp, ast.Call)):
                    source[_span(node)].append(node)
                for _, children in ast.iter_fields(node):
                    if isinstance(children, list):
                        for i, entry in enumerate(children):
                            if i and isinstance(entry, ast.AugAssign):
                                previous[entry] = children[i - 1]
            for row in unit.stmts:
                self.count["operator_ir_rows"] += 1
                ir_at[_span(row), type(row)].append(row)
            self.units[unit.scope_id] = source, ir_at, previous
        return self.units[unit.scope_id]

    def source(self, unit, st):
        src, at, _ = self.index(unit)
        require(single(at.get((_span(st), type(st)), ()), "site") is st, "statement_identity")
        return single(src.get(_span(st), ()), "syntax")

    def statement(self, unit, expr, cls):
        _, at, _ = self.index(unit)
        return single(at.get((_span(expr), cls), ()), "statement")

    def _adjacent(self, unit, st, expr, candidate):
        previous = self.index(unit)[2].get(expr)
        require(isinstance(previous, ast.Assign) and len(previous.targets) == 1 and
                name(previous.targets[0]) == st.target, "adjacent_assignment")
        host, copy = self.w.layout[candidate.copy]
        require(host is unit and isinstance(copy, ir.IRCopyVar) and copy.source == st.target and
                copy.target == candidate.left and self.w.single(unit, copy.target) is copy and
                _span(copy) == _span(expr.target), "operand_copy")
        require(candidate.allocation < copy.stmt_id < st.stmt_id, "copy_order")
        return previous.value, expr.value

    def operands(self, unit, st, candidate):
        expr = self.source(unit, st)
        if isinstance(st, ops.IRAugAssign):
            require(isinstance(expr, ast.AugAssign) and name(expr.target) == st.target and
                    _BIN.get(type(expr.op)) == st.op.name and candidate.copy is not None,
                    "augmented")
            require(unit.kind is ir.ScopeKind.FUNCTION and st.target in unit.local_vars and
                    st.target not in unit.free_vars | unit.cell_vars | unit.global_vars,
                    "augmented_scope")
            return self._adjacent(unit, st, expr, candidate)
        if isinstance(st, ops.IRUnaryOp):
            require(isinstance(expr, ast.UnaryOp) and
                    _UNARY.get(type(expr.op)) == (st.op.name, candidate.operation), "unary")
            return expr.operand, None
        if isinstance(expr, ast.BinOp):
            require(_BIN.get(type(expr.op)) == st.op.name, "binary")
            return expr.left, expr.right
        require(isinstance(expr, ast.Compare) and len(expr.ops) == 1 and
                _BIN.get(type(expr.ops[0])) == st.op.name, "comparison")
        return expr.left, expr.comparators[0]

    def delegation(self, member, fn, st, params):
        self.count["operator_bind_checks"] += 1
        shape = bind(member, st, None, params)
        require(shape and shape[0], "operator_arity")
        host = member.scope
        receiver = shape[0]
        require(not self.w.binding.get((host.scope_id, receiver)), "self_rebound")
        support.local(self.reader, host, receiver)
        ret = single(body(fn), "delegation_body")
        require(isinstance(ret, ast.Return), "delegation_return")
        value = ret.value
        if isinstance(value, (ast.BinOp, ast.Compare)):
            value = value.left
        elif isinstance(value, ast.UnaryOp):
            value = value.operand
        require(isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and
                name(value.func.value) == receiver and not value.args and not value.keywords,
                "delegation")
        inner = self.statement(host, value, ir.IRCallStmt)
        load = self.w.single(host, inner.func_var)
        require(isinstance(load, ir.IRLoadAttr) and load.base_var == receiver and
                load.attr_name == value.func.attr and _span(load) == _span(value.func) and
                load.stmt_id < inner.stmt_id, "delegation_load")
        require(arguments(inner) == ((), ()), "delegation_arguments")
        self.reader.load(host, load)
        return inner, load.attr_name

    def allocation(self, auth, unit, expr, call, token, raw, labels):
        rr = self.reader
        owner = auth.owner.qualname
        require(isinstance(expr, ast.Call) and self.statement(unit, expr, ir.IRCallStmt) is call,
                "fresh_source")
        require(isinstance(expr.func, ast.Name) and expr.func.id == call.func_var and
                self.w.symbol(unit.module_qualname, expr.func, self.w.classes) == owner,
                "constructor_symbol")
        require(call.func_var not in unit.free_vars and (unit.kind is ir.ScopeKind.MODULE or
                call.func_var not in unit.local_vars), "constructor_shadow")
        require((call.stmt_id, owner) in self.ev.exact and rr.supported(call.stmt_id, owner),
                "class_call")
        if auth.initializer:
            require(rr.supported(call.stmt_id, auth.initializer.scope.qualname), "initializer_call")
        params = arguments(call)
        require(params is not None, "unpacking")
        src, dst = support.check_call(rr, unit, call, *params)
        require(src.positives == {auth.token} and not src.opened, "current_class")
        require(dst.positives == {token}, "current_allocation")
        kind, _, where, cls = rr.atom(token)
        require((kind, where, cls) == ("INSTANCE", call.stmt_id, owner), "instance")
        rr.constructed(token, auth.token)
        for label in sorted({raw, call.target}):
            cell = support.local(rr, unit, label)
            require(token in cell.positives, "operand_value")
            require((cell.slot, token, owner, call.stmt_id) in
                    self.ev.anchors.get(var(unit.scope_id, label), ()), "operand_fact")
        support.pristine(rr, token, sorted(labels | guards._LAYOUT))
        self.count["operator_bind_checks"] += int(auth.initializer is not None)
        guards.unescaped(self, auth, call, expr, labels)
        return dst.slot

    def other(self, unit, right, expr, auth, labels, site):
        if expr is None:
            return ()
        if isinstance(expr, ast.Constant) and type(expr.value) in (int, float, str, bytes, bool):
            write = self.w.single(unit, right)
            require(isinstance(write, ir.IRAssignConst) and
                    type(expr.value) is type(write.lit_val) and write.lit_val == expr.value and
                    _span(write) == _span(expr) and write.stmt_id < site, "scalar")
            return (Step(write.stmt_id, "literal_rhs", type(expr.value).__name__),)
        call = self.w.single(unit, right)
        require(isinstance(call, ir.IRCallStmt) and call.stmt_id < site, "rhs_priority")
        token, cls = single(_physical(self.ev, unit, right, call.stmt_id), "rhs_root")
        require(cls == auth.owner.qualname, "reflected_priority")
        self.allocation(auth, unit, expr, call, token, right, labels)
        return (Step(call.stmt_id, "same_type_rhs", cls),)

    def _live(self, unit, st, creation, candidate, labels):
        # The operator checker already verifies allocation, argument and helper
        # identities, including supported nonstandard initializers and setters.
        cls = self.reader.s._constructed_instances.get(candidate.token)
        return (
            self.auth.live(unit, st)
            and self.auth.reaches(unit, creation.func_var, creation, cls)
            and all(
                self.auth.member(candidate.cls, key) for key in labels if key in self.reader.stores
            )
        )

    def verify(self, candidate):
        w, ev, reader = self.w, self.ev, self.reader
        unit, st = w.layout[candidate.site]
        guards.scope(self, unit)
        require(_role(st) == (candidate.operation, candidate.left, candidate.right), "operation")
        host, creation = w.layout[candidate.allocation]
        require(host is unit and isinstance(creation, ir.IRCallStmt) and
                creation.stmt_id < st.stmt_id, "allocation_order")
        left, right = self.operands(unit, st, candidate)
        if candidate.copy is None:
            require(self.w.single(unit, candidate.left) is creation and
                    creation.target == candidate.left, "direct_operand")
        else:
            require(creation.target == st.target, "assignment_target")
        roles = (candidate.left,) if right is None else (candidate.left, candidate.right)
        support.check_call(reader, unit, st, roles, (), operator=True)
        require(candidate.site not in ev.closed, "closed_operator")
        owner = w.classes[candidate.cls]
        operator, fn = guards.method(self, owner, candidate.operation)
        inner, label = self.delegation(operator, fn, st, (roles[1:], ()))
        labels = {candidate.operation, label}
        if candidate.copy is not None:
            inplace = "__i" + candidate.operation[2:]
            require(inplace not in w.index.writes.get(candidate.cls, ()), "inplace_first")
            labels.add(inplace)
        require(label not in guards._SPECIAL | guards._LAYOUT and not label.startswith("__"),
                "special_helper")
        target, _ = guards.method(self, owner, label, declaration_only=True)
        self.count["operator_bind_checks"] += 1
        require(bind(target, inner, None, ((), ())) is not None, "helper_arity")
        src, _ = support.check_call(reader, operator.scope, inner, (), ())
        require(not src.positives and inner.stmt_id not in ev.closed, "existing_target")
        support.local(reader, operator.scope, inner.func_var)
        auth = guards.authorize(self, unit, candidate.cls, labels)
        anchor = self.allocation(
            auth, unit, left, creation, candidate.token, candidate.left, labels
        )
        rhs = self.other(unit, candidate.right, right, auth, labels, candidate.site)
        copy = ()
        if candidate.copy is not None:
            copy = (Step(candidate.copy, "adjacent_copy", candidate.cls),)
        proof = Origin(anchor, candidate.allocation, None, (
            Step(candidate.allocation, "fresh_operand", candidate.cls), *copy, *rhs,
            Step(candidate.site, "forward_operator", operator.scope.qualname),
            Step(inner.stmt_id, "inner_dispatch", target.scope.qualname),
        ))
        event = Event(inner.stmt_id, operator.scope.scope_id, target.scope.scope_id,
                      "operator_delegation", Receiver(candidate.cls, candidate.token), proof)
        if self._live(unit, st, creation, candidate, labels):
            return event
        return limited(replace(event, operation="conditional_operator_delegation"))


def supplement(ctx, engine, plan):
    if not plan.operator_checks or engine.table.stop or ctx.s._budget_exhausted:
        return
    elapsed = perf_counter_ns()
    start = process_time_ns()
    counts = engine.count
    menu = discover(engine.world, engine.ev, counts)
    todo = order(menu, plan.operator_priority)[:plan.operator_checks]
    counts["operator_remaining"] = len(menu) - len(todo)
    if todo:
        reader = support.Reader(ctx, counts)
        first = Check(engine.world, engine.ev, reader)
        replay = Check(engine.world, engine.ev, reader)
        mark = process_time_ns()
        counts["operator_setup_ns"] += mark - start
        for site in todo:
            counts["operator_attempts"] += 1
            try:
                event = first.verify(menu[site])
                counts["operator_replays"] += 1
                require(event == replay.verify(menu[site]), "replay")
            except Refused as error:
                counts["operator_reject_" + str(error)] += 1
                continue
            counts["operator_verified"] += 1
            key = event.site, event.target
            existing = engine.table.events.get(key)
            if (existing and existing.exact) or (
                event.site, engine.world.units[event.target].qualname
            ) in engine.ev.exact:
                counts["operator_redundant"] += 1
                continue
            engine.table.events[key] = event
            counts["operator_emitted" if event.exact else "operator_conditional"] += 1
        counts["operator_verification_ns"] += process_time_ns() - mark
    counts["operator_total_ns"] += process_time_ns() - start
    counts["operator_elapsed_ns"] += perf_counter_ns() - elapsed
