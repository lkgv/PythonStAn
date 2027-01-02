"""Positive callback calls through immutable receiver-owned tuple tables.

Check actual constructor and consumer receiver tokens. A row contributes
only when the exact tuple and bound method are present at the original
lowered producer sites. No hypothesis is added, no receiver is invented,
and no earlier closed dispatch is replaced.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.registry_guard_v31 import Refused, name, require, single
from pythonstan.tcb_core.gates.witness_reaching_v31 import limited
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_receiver_guard_v31 import (
    HOOKS,
    primitive_selector,
    selector,
    stable,
)
from pythonstan.tcb_core.gates.witness_registry_v31 import Reader, Registry, body
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.lattice import intern_table as ids


@dataclass(frozen=True, slots=True)
class Loop:
    owner: ir.IRScopeUnit
    consumer: ir.IRScopeUnit
    call: ir.IRCallStmt
    raw: str
    label: str
    index: int
    load: ir.IRLoadAttr
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class Setup:
    producer: ir.IRScopeUnit
    receiver: str
    store: ir.IRStoreAttr
    allocation: ir.IRAllocObj
    values: tuple


class TupleReader(Reader):
    def atom(self, i):
        obj = self.s._intern.get_atom(i)
        return obj.kind, obj.qualname, obj.class_qualname, obj.alloc_stmt_id, obj.receiver_atom


def first(fn):
    values = (*fn.args.posonlyargs, *fn.args.args)
    require(values, "first")
    return values[0].arg


def attr(expr, obj, key=None):
    return (
        isinstance(expr, ast.Attribute)
        and name(expr.value) == obj
        and (key is None or expr.attr == key)
    )


def invocation(loop):
    # A predicate can select one callback from each row. The proof establishes
    # only its possible dispatch on the normal branch. It says nothing about
    # predicate truth, exclusivity, coverage or the absence of a fall-through.
    target = loop.target
    require(isinstance(target, ast.Tuple) and len(target.elts) == 2, "pair_target")
    names = tuple(name(t) for t in target.elts)
    require(all(names) and len(set(names)) == 2, "distinct")
    require(not loop.orelse and len(loop.body) in (1, 2), "loop_body")
    top = loop.body[-1]
    require(len(loop.body) == 2 or isinstance(top, ast.Expr), "unconditional_exit")
    if len(loop.body) == 2:
        assign, branch = loop.body
        require(
            isinstance(assign, ast.Assign)
            and len(assign.targets) == 1
            and isinstance(assign.value, ast.Call)
            and isinstance(branch, ast.If)
            and not branch.orelse
            and len(branch.body) == 1,
            "guard",
        )
        token = name(assign.targets[0])
        require(token and token not in names and name(branch.test) == token, "predicate")
        top = branch.body[0]
    require(isinstance(top, (ast.Return, ast.Expr)) and isinstance(top.value, ast.Call), "direct")
    use = top.value
    key = name(use.func)
    require(key in names, "callback")
    index = names.index(key)
    if len(loop.body) == 2:
        require(attr(loop.body[0].value.func, names[1 - index]), "selector")
    return use, index


def unique(scope, point, tag):
    return single(
        (n for n in scope.stmts if isinstance(n, tag) and _span(n) == _span(point)), "coordinate"
    )


class Proof:
    def __init__(self, registry):
        self.r = registry
        self.w = registry.world
        self.read = registry.reader
        self.ev = registry.facts
        self.count = registry.count
        self.guards = registry.guards

    def writer(self, scope, key, kind):
        st = self.w.single(scope, key)
        require(isinstance(st, kind), "writer")
        return st

    def member(self, owner, key):
        m = self.w.member(owner.qualname, key)
        require(
            m
            and not m.guarded
            and m.binding == "method"
            and m.scope.parent_scope_id == owner.scope_id,
            "member",
        )
        self.r.declaration(m.scope)
        info = self.w.lens.defs.get(m.scope.qualname)
        require(
            info and isinstance(info.node, ast.FunctionDef) and not info.node.decorator_list,
            "decorated",
        )
        require(
            not any(isinstance(c, (ast.Yield, ast.YieldFrom)) for c in ast.walk(info.node)),
            "generator",
        )
        return m, info.node

    def capture_loop(self, consumer, node, loop):
        self.r.checked(consumer)
        owner = self.r.checked(self.w.units.get(consumer.parent_scope_id))
        require(owner.kind is ir.ScopeKind.CLASS and owner.qualname in self.w.classes, "owner")
        require(self.w.lineage_ok(owner.qualname), "mro")
        m, fn = self.member(owner, node.name)
        require(m.scope is consumer and fn is node and loop is body(fn)[0], "normal_body")
        raw = first(node)
        require(
            not self.w.binding.get((consumer.scope_id, raw)) and attr(loop.iter, raw), "receiver"
        )
        label = loop.iter.attr
        use, index = invocation(loop)
        selector(loop, fn)
        call = unique(consumer, use, ir.IRCallStmt)
        require(
            call.stmt_id not in self.ev.closed
            and call.stmt_id not in consumer.compiler_only_dispatch_ids,
            "closed",
        )
        require(arguments(call) is not None, "packs")
        unpack = unique(consumer, loop.target, ir.IRCallStmt)
        require(
            unpack.func_var == "$opaque_unpack"
            and not unpack.kw_args
            and len(unpack.pos_args) == 1
            and not unpack.pos_args[0][1],
            "unpack",
        )
        step = self.writer(consumer, unpack.pos_args[0][0], ops.IRUnaryOp)
        it = self.writer(consumer, step.operand_var, ops.IRUnaryOp)
        load = self.writer(consumer, it.operand_var, ir.IRLoadAttr)
        require(
            step.op is ops.UnaryOpKind.ITER_NEXT
            and it.op is ops.UnaryOpKind.ITER_INIT
            and not step.is_async_iteration
            and not it.is_async_iteration
            and _span(load) == _span(loop.iter)
            and load.base_var == raw
            and load.attr_name == label,
            "tuple_load",
        )
        path = [load, it, step, unpack]
        for ix, key in enumerate(loop.target.elts):
            copy = self.writer(consumer, name(key), ir.IRCopyVar)
            field = self.writer(consumer, copy.source, ir.IRLoadSubscr)
            pos = self.writer(consumer, field.index_var, ir.IRAssignConst)
            require(
                _span(copy) == _span(key)
                and not copy.may_read_unbound
                and field.base_var == unpack.target
                and type(pos.lit_val) is int
                and pos.lit_val == ix,
                "tuple_index",
            )
            path.extend((field, copy))
        if call.func_var != name(use.func):
            via = self.writer(consumer, call.func_var, ir.IRCopyVar)
            require(via.source == name(use.func) and _span(via) == _span(use.func), "temporary")
            path.append(via)
        order = [consumer.stmts.index(s) for s in (*path, call)]
        require(order == sorted(order), "order")
        return Loop(
            owner,
            consumer,
            call,
            raw,
            label,
            index,
            load,
            tuple(Step(st.stmt_id, "tuple_read", label) for st in path),
        )

    def interference(self, owner, label, store):
        self.guards.index()
        require(not self.guards.mutable_code, "code")
        require(("*", label) not in self.guards.impure, "dynamic_write")
        for cls in self.w.order(owner.qualname):
            for key in (
                label,
                "__getattribute__",
                "__getattr__",
                "__setattr__",
                "__delattr__",
                "__new__",
                "__init_subclass__",
                "__class_getitem__",
            ):
                require(
                    key not in self.w.index.writes.get(cls, ())
                    and (cls, key) not in self.guards.replacements,
                    "custom_access",
                )
        for other, st in self.guards.external.get(label, ()):
            if not isinstance(st, ir.IRStoreAttr) or st is store:
                continue
            host = self.w.units.get(other.parent_scope_id)
            src = self.w.lens.defs.get(other.qualname)
            require(
                host
                and host.kind is ir.ScopeKind.CLASS
                and src
                and first(src.node) == st.base_var
                and not self.w.binding.get((other.scope_id, st.base_var))
                and self.w.lineage_ok(host.qualname)
                and set(self.w.order(host.qualname)).isdisjoint(self.w.order(owner.qualname)),
                "other_write",
            )
        # Computed mutations on this receiver are not represented as IRStoreAttr.
        for info in self.w.lens.defs.values():
            if info.owner != owner.qualname:
                continue
            for n in ast.walk(info.node):
                if isinstance(n, ast.Call):
                    mutator = name(n.func) or getattr(n.func, "attr", "")
                    require(
                        mutator
                        not in (
                            "setattr",
                            "delattr",
                            "__setattr__",
                            "__delattr__",
                            "vars",
                            "exec",
                            "eval",
                        ),
                        "dynamic_owner",
                    )
                if isinstance(n, ast.Attribute):
                    require(n.attr != "__dict__", "owner_dict")

    def capture_setup(self, loop):
        owner = loop.owner
        m, fn = self.member(owner, "__init__")
        ctor = self.r.checked(m.scope)
        raw = first(fn)
        require(not self.w.binding.get((ctor.scope_id, raw)), "rebound")
        statements = body(fn)
        require(
            statements
            and all(
                isinstance(s, ast.Assign) and len(s.targets) == 1 and attr(s.targets[0], raw)
                for s in statements
            ),
            "linear_init",
        )
        entry = single((s for s in statements if attr(s.targets[0], raw, loop.label)), "field")
        row = entry.value
        require(isinstance(row, ast.Tuple) and 1 <= len(row.elts) <= 32, "table")
        store = unique(ctor, entry.targets[0], ir.IRStoreAttr)
        allocation = self.writer(ctor, store.value_var, ir.IRAllocObj)
        require(
            store.base_var == raw
            and store.attr_name == loop.label
            and allocation.alloc_kind == "tuple"
            and allocation.stmt_id < store.stmt_id
            and _span(allocation) == _span(row)
            and len(allocation.elem_vars) == len(row.elts),
            "table_ir",
        )
        self.interference(owner, loop.label, store)
        stable(self.r, owner, (*HOOKS, "__init__"))
        return Setup(ctor, raw, store, allocation, tuple(row.elts))

    def token(self, slot, at):
        data = self.read.read(slot)
        require(data and data[1], "tuple_slot")

        def valid(i):
            kind, _, typ, site, _ = self.read.atom(i)
            return kind is ids.AtomKind.INSTANCE and typ == "builtins.tuple" and site == at.stmt_id

        return single((i for i in data[1] if valid(i)), "tuple_atom")

    def grounding(self, loop, setup):
        ctor = setup.producer.scope_id
        host = loop.consumer.scope_id
        expected = loop.owner.qualname
        table = self.token(ids.make_var_slot_desc(ctor, setup.allocation.target), setup.allocation)
        incoming = self.token(ids.make_var_slot_desc(host, loop.load.target), setup.allocation)
        require(table == incoming, "tuple_identity")
        actual = {
            i for k, i, c, t in self.ev.anchors.get(var(ctor, setup.receiver), ()) if c == expected
        }
        for slot, oid, cls, site in sorted(self.ev.anchors.get(var(host, loop.raw), ())):
            if cls != expected or oid not in actual or self.ev.allocations.get((site, cls)) != oid:
                continue
            if (site, cls) not in self.ev.exact:
                continue
            self.count["tuple_receiver_checks"] += 1
            try:
                stored = self.token(ids.make_field_slot_desc(oid, loop.label), setup.allocation)
            except Refused:
                continue
            if stored == table:
                yield slot, oid, site

    def method(self, loop, setup, index, node, receivers):
        require(isinstance(node, ast.Tuple) and len(node.elts) == 2, "pair_literal")
        expr = node.elts[loop.index]
        fn = self.w.lens.defs[loop.consumer.qualname].node
        primitive_selector(body(fn)[0], loop.index, node.elts[1 - loop.index])
        require(attr(expr, setup.receiver), "bound_source")
        method, _fn = self.member(loop.owner, expr.attr)
        stable(self.r, loop.owner, (expr.attr,))
        require(
            ("*", expr.attr) not in self.guards.impure
            and (loop.owner.qualname, expr.attr) not in self.guards.replacements,
            "method_write",
        )
        row = self.writer(setup.producer, setup.allocation.elem_vars[index], ir.IRAllocObj)
        require(
            row.alloc_kind == "tuple"
            and len(row.elem_vars) == 2
            and _span(row) == _span(node)
            and row.stmt_id < setup.allocation.stmt_id,
            "pair_ir",
        )
        use = self.writer(setup.producer, row.elem_vars[loop.index], ir.IRLoadAttr)
        require(
            use.base_var == setup.receiver
            and use.attr_name == expr.attr
            and _span(use) == _span(expr)
            and use.stmt_id < row.stmt_id,
            "bound_ir",
        )
        uid = setup.producer.scope_id
        self.token(ids.make_var_slot_desc(uid, row.target), row)
        bound = self.read.read(ids.make_var_slot_desc(uid, use.target))
        require(bound and bound[1], "bound_slot")
        name_ = method.scope.qualname
        match = set()
        active = set()
        for token in bound[1]:
            kind, qual, _, _, obj = self.read.atom(token)
            if kind is ids.AtomKind.BOUND_METHOD and obj is not None and qual == name_:
                match.add(obj)
                if self.r.auth.reaches(setup.producer, use.target, row, token):
                    active.add(obj)
        auth = self.r.auth
        host = loop.owner.qualname
        candidates = [(s, o, a) for s, o, a in receivers if o in match]
        physical = next((item for item in candidates
                         if item[1] in active
                         and auth.root(var(loop.consumer.scope_id, loop.raw), item[0], item[1], host, item[2])
                         and auth.field(host, loop.label, item[1], expected=setup.store, at=loop.load)
                         and auth.member(host, expr.attr)), None)
        support = physical or next(iter(candidates), None)
        require(support, "bound_receiver")
        slot, obj, allocation = support
        self.count["tuple_argument_checks"] += 1
        require(bind(method, loop.call, None, arguments(loop.call)) is not None, "arguments")
        path = (
            Step(allocation, "allocate", loop.owner.qualname),
            Step(use.stmt_id, "method", name_),
            Step(row.stmt_id, "row", str(index)),
            Step(setup.allocation.stmt_id, "tuple", loop.label),
            Step(setup.store.stmt_id, "store", loop.label),
            *loop.steps,
            Step(loop.call.stmt_id, "invoke", name_),
        )
        proof = Origin(slot, allocation, None, path)
        event = Event(
            loop.call.stmt_id,
            loop.consumer.scope_id,
            method.scope.scope_id,
            "tuple_registry",
            Receiver(loop.owner.qualname, obj),
            proof,
        )
        if physical:
            return event
        self.count["tuple_conditional"] += 1
        return limited(event)

    def run(self, limit=64):
        checked = 0
        for q, fn in self.w.lens.defs.items():
            if not fn.owner or not isinstance(fn.node, ast.FunctionDef):
                continue
            statements = body(fn.node)
            if not statements:
                continue
            loop = statements[0]
            if (
                not isinstance(loop, ast.For)
                or not isinstance(loop.target, ast.Tuple)
                or not isinstance(loop.iter, ast.Attribute)
            ):
                continue
            self.count["tuple_channels_checked"] += 1
            try:
                host = single(self.w.keys.get(q, ()), "identity")
                info = self.capture_loop(host, fn.node, loop)
                setup = self.capture_setup(info)
                receivers = tuple(self.grounding(info, setup))
                require(receivers, "no_receiver")
            except Refused as e:
                self.count["tuple_skip_" + str(e)] += 1
                continue
            self.count["tuple_channels"] += 1
            for index, row in enumerate(setup.values):
                if checked >= limit:
                    self.count["tuple_cap"] += 1
                    return
                checked += 1
                self.count["checks"] += 1
                self.count["tuple_checks"] += 1
                try:
                    event = self.method(info, setup, index, row, receivers)
                except Refused as e:
                    self.count["tuple_skip_" + str(e)] += 1
                    continue
                table = self.r.table
                prior = table.events.get((event.site, event.target))
                if prior is None or not prior.exact:
                    table.events[event.site, event.target] = event
                    self.count["tuple_events"] += 1


def supplement(ctx, table):
    if not ctx.s._budget_exhausted:
        Proof(Registry(table, TupleReader(ctx))).run()
