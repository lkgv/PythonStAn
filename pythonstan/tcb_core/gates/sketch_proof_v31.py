"""One explicitly non-closing path from a named bridge to a bound invocation."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import sketch_bridge_v31 as bridge
from pythonstan.tcb_core.gates.sketch_site_v31 import Program, Refused, Request, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event, returned, var
from pythonstan.tcb_core.gates.witness_world_v31 import _bound
from pythonstan.tcb_core.options import ContractKind


def _alias(p, cls, key, operation):
    w = p.w
    for base in w.order(cls):
        if key not in w.index.writes.get(base, ()):
            continue
        unit = w.classes[base]
        node = w.lens.classes[base]
        require(not _bound(w.lens.modules[unit.module_qualname], node, "property"), "shadow")
        matches = [
            n
            for n in node.body
            if isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and n.targets[0].id == key
        ]
        require(len(matches) == 1, "alias")
        rhs = matches[0].value
        require(
            isinstance(rhs, ast.Call)
            and isinstance(rhs.func, ast.Name)
            and rhs.func.id == "property"
            and not rhs.keywords,
            "alias",
        )
        pos = int(operation == "write")
        require(pos < len(rhs.args) and isinstance(rhs.args[pos], ast.Name), "alias")
        # The installed function is the class-body value at declaration,
        # even if the subclass later overrides its original name.
        name = rhs.args[pos].id
        fn = w.member(base, name)
        require(
            fn and fn.binding == "method" and fn.scope.parent_scope_id == unit.scope_id, "alias"
        )
        assigned = w.single(unit, key)
        stored = w.single(unit, name)
        require(
            assigned
            and isinstance(stored, ir.IRFuncDef)
            and stored.child_scope_id == fn.scope.scope_id
            and stored.stmt_id < assigned.stmt_id,
            "alias_binding",
        )
        return fn
    raise Refused("alias")


def resolve(p, q, use, cls):
    w = p.w
    key, args = use.label, use.params
    action = q.operation
    m = w.member(cls, key, action="write" if action == "write" else "read")
    if action in ("method", "item"):
        require(
            q.action == action and m and m.binding in ("method", "classmethod", "staticmethod"),
            "lookup",
        )
    elif q.action == action:
        require(m and m.binding == "property", "property")
    elif q.action == "property_alias":
        m = _alias(p, cls, key, action)
    elif q.action == "descriptor":
        installed = w.descriptor(cls, key)
        require(installed, "descriptor")
        _, cls, _ = installed
        write = action == "write"
        m = w.member(cls, "__set__" if write else "__get__")
        args = (use.stmt.base_var, use.stmt.value_var if write else None), ()
        require(m and m.binding == "method", "descriptor")
    elif q.action == "fallback":
        require(action == "read" and not m, "shadow")
        require(
            not any(
                key in w.index.writes.get(b, ()) or p.stores.get((b, key)) for b in w.order(cls)
            ),
            "declared",
        )
        m = w.member(cls, "__getattr__")
        args = (None,), ()
        require(m and m.binding == "method", "fallback")
    else:
        raise Refused("action")
    require(norm(m.scope.qualname) == q.target, "target")
    # Property setters/getters can have the same name. In that case the
    # specific descriptor action, not the string, must have chosen the body.
    if m.binding != "property":
        require(p.lookup(q.target) is m.scope, "ambiguous_target")
    shape = bind(m, use.stmt, None, args, bound=m.binding != "staticmethod")
    require(shape is not None, "binding")
    return m, shape, cls


@dataclass(frozen=True, slots=True)
class Match:
    event: Event
    use: object
    member: object
    shape: tuple


def check(p, facts, req, idx):
    q = Request.decode(req)
    use = p.resolve(q)
    se = use.stmt.stmt_id
    require(se not in facts.closed, "closed")
    raw = var(use.unit.scope_id, use.variable)
    require(raw not in facts.known, "closed_operand")
    cls = p.lookup(q.owner)
    require(cls.qualname in p.w.classes, "class")
    # The current expressions and definitions entirely determine each step.
    # q can schedule a reconstruction but cannot supply a step or authority.
    producer = bridge.rebuild(p, q, use)
    member, shape, name = resolve(p, q, use, cls.qualname)
    proof = Origin(
        None,
        None,
        idx,
        (
            Step(producer.stmt_id, q.bridge, q.producer),
            Step(se, "open_receiver", cls.qualname),
            Step(se, q.action, member.scope.qualname),
        ),
    )
    event = Event(
        se,
        use.unit.scope_id,
        member.scope.scope_id,
        "sketch_" + q.action,
        Receiver(name, None),
        proof,
    )
    return Match(event, use, member, shape)


def enter(engine, receipt):
    """Propagate only a weak route. Every result arc retains the open premise."""
    e = receipt.event
    u, st = receipt.use.unit, receipt.use.stmt
    require(not e.exact and e.receiver.ident is None and e.proof.anchor is None, "grade")
    dest = var(e.host, st.target) if getattr(st, "target", None) else None
    if e.operation == "sketch_descriptor":
        # The installed descriptor is a distinct receiver. Its implicit
        # arguments have no corresponding source variables for all positions.
        if dest:
            engine.table.link(returned(e.target), dest, st, "result", e.proof, guarded=True)
        return
    engine.transfers.enter(u, st, receipt.member, receipt.shape, e.receiver, e.proof, dest)


def release(engine, plan, *, propagate=True):
    queries = [(i, q) for i, q in enumerate(plan.queries) if q.kind is ContractKind.ROLE_EVENT]
    if not queries or engine.table.stop:
        return
    start = process_time_ns()
    table = engine.table
    before = dict(table.events)
    p = Program(engine.world)
    tally = Counter()
    for i, q in queries:
        tally["attempts"] += 1
        try:
            receipt = check(p, engine.ev, q, i)
        except Refused as exc:
            tally["refused"] += 1
            tally["reason_" + str(exc)] += 1
            continue
        e = receipt.event
        tally["bound"] += 1
        key = e.site, e.target
        if key in table.events:
            tally["covered"] += 1
            continue
        table.events[key] = e
        tally["direct"] += 1
        if propagate:
            enter(engine, receipt)
    if propagate:
        table.drain(engine.transfers.consume)
    if any(table.events.get(k) != v for k, v in before.items()):
        raise ValueError("Open sketches changed a prior receipt")
    for k, ev in table.events.items():
        if k in before:
            continue
        if ev.exact or ev.receiver.ident is not None or ev.proof.anchor is not None:
            raise ValueError("Open evidence escaped its proof stratum")
    tally["derived"] = len(table.events) - len(before) - tally["direct"]
    tally["cpu_ns"] = process_time_ns() - start
    table.count.update({"role_" + k: v for k, v in tally.items()})
