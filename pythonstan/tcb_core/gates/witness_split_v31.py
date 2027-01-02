"""Conditional direct calls inside property accessors sharing one Python name.

The source identity of such a body is (class, accessor action, signed span,
scope ID). Do not assign it an entry receiver or a normal return. Each method
use stands alone and cannot introduce hypotheses in another scope.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_search_v31 import first, receiver
from pythonstan.tcb_core.gates.witness_table_v31 import Table, var
from pythonstan.tcb_core.gates.witness_transfer_v31 import Transfers


class Sink(Table):
    def link(self, left, right, st, op, context=None, *, guarded=False):
        """Keep the direct dispatch, and permanently discard continuation arcs."""
        self.count["skipped_links"] += 1


class Terminal(Transfers):
    def enter(self, unit, st, member, shape, value, child, out):
        """A structural match is local to this operation."""
        return


def _same_scopes(scopes, read, write):
    a, b = scopes
    return (read is a and write is b) or (read is b and write is a)


def _members(world, cls, label, scopes):
    if len(scopes) != 2:
        return
    rd = world.member(cls, label)
    wr = world.member(cls, label, action="write")
    if not rd or not wr or rd.binding != "property" or wr.binding != "property":
        return
    if rd.guarded or wr.guarded or rd.scope is wr.scope:
        return
    # Both records share a qualified name. Compare the actual scope objects.
    if _same_scopes(scopes, rd.scope, wr.scope):
        return rd, wr


def _pairs(tree):
    definitions = defaultdict(list)
    for node in tree.body:
        if type(node) is ast.FunctionDef:
            definitions[node.name].append(node)
    for label, nodes in sorted(definitions.items()):
        if len(nodes) == 2:
            yield label, nodes


def accessors(world, allow, count):
    for cls, unit in world.classes.items():
        if not allow(cls):
            continue
        for label, nodes in _pairs(world.lens.classes[cls]):
            name = cls + "." + label
            if name not in world.lens.ambiguous or not allow(name):
                continue
            count["pairs"] += 1
            pair = _members(world, cls, label, world.keys.get(name, ()))
            if not pair:
                continue
            marks = [
                x
                for x in world.binding.get((unit.scope_id, label), ())
                if isinstance(x, ir.IRFuncDef)
            ]
            if len(marks) != 2:
                continue
            rd, wr = pair
            valid = checked_pair(world, unit, cls, name, nodes, marks, rd, wr, count)
            if valid:
                count["accepted_pairs"] += 1
                yield from valid


def _matches(unit, name, scope, declaration, node):
    return (
        scope.parent_scope_id == unit.scope_id
        and scope.qualname == name
        and scope.kind is ir.ScopeKind.FUNCTION
        and declaration.child_scope_id == scope.scope_id
        and _span(declaration) == _span(node)
        and not any(isinstance(item, (ast.Yield, ast.YieldFrom)) for item in ast.walk(node))
    )


def checked_pair(world, unit, cls, name, nodes, marks, rd, wr, count):
    valid = []
    for i, (m, s, n) in enumerate(zip((rd, wr), marks, nodes, strict=True)):
        u = m.scope
        if not _matches(unit, name, u, s, n):
            return
        count["binder_checks"] += 1
        shape = bind(m, s, None, ((None,) if i else (), ()))
        formal = first(u)
        if not shape or not formal or formal != shape[0]:
            count["bad_binding"] += 1
            return
        if world.binding.get((u.scope_id, formal)):
            return
        valid.append((u, s, formal, cls, "setter_body" if i else "getter_body"))
    return valid


def actions(w, u, formal):
    for st in u.stmts:
        if st.stmt_id in u.compiler_only_dispatch_ids:
            continue
        if isinstance(st, ir.IRCallStmt):
            load = receiver(w, u, st)
            if (
                load
                and load.base_var == formal
                and load.stmt_id not in u.compiler_only_dispatch_ids
            ):
                yield st, load.attr_name
        elif (
            isinstance(st, (ir.IRLoadAttr, ir.IRStoreAttr, ir.IRLoadSubscr, ir.IRStoreSubscr))
            and st.base_var == formal
        ):
            yield st, None


def _publish(engine, allow, table, count):
    w = engine.world
    # The temporary table never drains links, never enters a body, and is discarded.
    if table.pending or table.values or table.links or table.stop:
        raise ValueError("Unexpected propagation")
    for key, event in table.events.items():
        if event.exact or event.proof.anchor is not None or event.receiver.ident is not None:
            raise ValueError("A property body cannot create an exact source")
        if key in engine.table.events:
            continue
        if not allow(w.units[event.target].qualname):
            continue
        engine.table.events[key] = event
        count["emitted"] += 1


def release(engine, allow):
    start = process_time_ns()
    w = engine.world
    table = Sink(w, engine.ev)
    transfer = Terminal(table)
    count = Counter()
    for u, decl, formal, cls, action in accessors(w, allow, count):
        if var(u.scope_id, formal) in engine.ev.known:
            count["known"] += 1
            continue
        for st, key in actions(w, u, formal):
            if st.stmt_id in engine.ev.closed:
                continue
            count["operations"] += 1
            value = Receiver(cls, None)
            proof = Origin(None, None, None, (Step(decl.stmt_id, action, cls),))
            transfer.consume(u, st, key, value, proof)
    _publish(engine, allow, table, count)
    count.update(table.count)
    count["cpu_ns"] = process_time_ns() - start
    engine.table.count.update({"accessor_" + k: v for k, v in count.items()})
    return count
