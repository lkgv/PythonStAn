"""One-way callback support from a private module registry.

An invocation needs a native callable atom at the registration site AND the
matching registrar parameter. The registration definition, collection identity,
copy, iterator and call are reconstructed from the trusted snapshot. This code
never creates an atom, marks a variable closed or schedules a callee. Each
published event is valid only for the settled revision which produced its table.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.registry_guard_v31 import (
    Guards,
    Refused,
    Restore,
    name,
    require,
    single,
)
from pythonstan.tcb_core.gates.witness_reaching_v31 import Authority, limited
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.global_base.constraints_decorators import decorator_stage
from pythonstan.tcb_core.lattice import intern_table as ids


def body(node):
    rows = node.body
    if (
        rows
        and isinstance(rows[0], ast.Expr)
        and isinstance(rows[0].value, ast.Constant)
        and type(rows[0].value.value) is str
    ):
        return rows[1:]
    return rows


def same_op(st, kind, before):
    require(isinstance(st, kind) and st.stmt_id < before.stmt_id, "lowering")
    return st


def signature(unit, call):
    shape = bind(Member(unit, "function", False), call, None, arguments(call), bound=False)
    require(shape is not None, "arity")
    return shape[1]


@dataclass(frozen=True, slots=True)
class Registration:
    module: ir.IRScopeUnit
    root: ir.IRCallStmt
    dispatcher: ir.IRScopeUnit
    write: ir.IRCallStmt
    formal: str
    consumer: ir.IRScopeUnit
    copy: ir.IRCallStmt
    advance: ops.IRUnaryOp
    sink: ir.IRCallStmt
    restoration: Restore | None


class Reader:
    """Read slot identities without interning a new value or joining split peers."""

    def __init__(self, ctx):
        self.s = ctx.s
        self.signed = ctx.signed
        self.blocks = ctx.s._builtin_blocks

    def declaration(self, unit):
        return self.signed(unit.qualname) is unit

    def formal(self, unit, name, site):
        scope = unit.scope_id
        desc = ids.SlotDescriptor(ids.SlotKind.PARAM, scope, name)
        frames = self.s._frames
        if scope not in frames.scopes:
            return self.read(desc)
        # A public entry may create another version. Require THIS exact ingress
        # to select the bit-zero route exclusively. Read only its private lane.
        require(
            scope in frames.clean
            and (scope, site, 0) in frames.routes
            and (scope, site, 1) not in frames.routes,
            "registration_route",
        )
        slot = self.s._intern._slot_map.get(desc)
        require(
            slot is not None
            and frames.owner.get(slot) == scope
            and slot in frames.mapping
            and frames.mapping[slot] != slot,
            "formal_version",
        )
        value = self.s._slot(slot)
        require(not value.v_heur, "formal_mixed")
        return slot, value.v_exact

    def safe(self, unit):
        frames = self.s._frames
        scope = unit.scope_id
        return (
            self.signed(unit.qualname) is unit
            and scope not in frames.active
            and (scope not in frames.scopes or scope in frames.clean)
        )

    def read(self, desc):
        intern = self.s._intern
        slot = intern._slot_map.get(desc)
        if slot is None:
            return None
        require(self.s._frames.public_peer(slot) is None, "split")
        value = self.s.get_slot_val(slot)
        require(not value.v_heur, "mixed")
        return slot, value.v_exact

    def namespace(self, unit, key):
        slot = self.s._intern._slot_map.get(ids.make_var_slot_desc(unit.scope_id, key))
        if slot is None or self.s._frames.public_peer(slot) is not None:
            return None
        value = self.s._slot(slot)
        if value.v_heur or value.omega_open or len(value.v_exact) != 1:
            return None
        atom = self.s._intern.get_atom(next(iter(value.v_exact)))
        return atom.kind.name, atom.qualname

    def builtin(self, tokens, key):
        def valid(token):
            atom = self.s._intern.get_atom(token)
            return (
                atom.kind in (ids.AtomKind.CLASS, ids.AtomKind.BUILTIN_FUNC)
                and atom.qualname == "builtins." + key
            )

        return all(valid(i) for i in tokens)

    def function(self, token, unit):
        atom = self.s._intern.get_atom(token)
        return atom.kind is ids.AtomKind.FUNCTION and atom.qualname == unit.qualname


class Registry:
    """All names are resolved by the current IR, never proposed member strings."""

    def __init__(self, table, reader):
        self.table = table
        self.world = table.world
        self.facts = table.ev
        self.count = table.count
        self.reader = reader
        self.writers = self.world.binding
        self.units = self.world.units
        self.modules = {
            u.module_qualname: u for u in self.units.values() if u.kind is ir.ScopeKind.MODULE
        }
        self.incoming = defaultdict(list)
        self.guards = Guards(self)
        self.auth = Authority(self.world, self.facts)
        for site, target in self.facts.exact:
            self.incoming[target].append(site)

    def declaration(self, unit):
        require(unit is not None and self.reader.declaration(unit), "unsigned")
        require(unit.module_qualname not in self.facts.polluted, "polluted")
        return unit

    def checked(self, unit):
        self.declaration(unit)
        require(self.reader.safe(unit), "quarantine")
        require(unit.scope_id not in self.facts.visited, "split")
        return unit

    def source_function(self, unit):
        info = self.world.lens.defs.get(unit.qualname)
        require(
            info is not None
            and unit.parent_scope_id == self.modules[unit.module_qualname].scope_id,
            "module_function",
        )
        require(isinstance(info.node, ast.FunctionDef) and not info.node.decorator_list, "wrapper")
        return info.node

    def primitive(self, unit, st, key):
        self.guards.primitive(unit, key)
        require(key not in unit.local_vars | unit.free_vars | unit.cell_vars, "builtin_shadow")
        require("builtins" not in self.modules, "builtin_module")
        require(
            st.func_var == key and not st.kw_args and not any(star for _, star in st.pos_args),
            "primitive_shape",
        )
        # A lexical fallback is usable only for a missing primitive summary.
        # A positive conflicting physical callee cannot be bypassed this way.
        existing = self.reader.read(ids.make_call_target_slot_desc(st.stmt_id))
        require(
            not existing or not existing[1] or self.reader.builtin(existing[1], key),
            "builtin_conflict",
        )

    def trace_iteration(self, consumer, sink, local):
        require(not local.may_read_unbound and local.stmt_id < sink.stmt_id, "unbound")
        prev = self.world.single
        advance = same_op(prev(consumer, local.source), ops.IRUnaryOp, local)
        start = same_op(prev(consumer, advance.operand_var), ops.IRUnaryOp, advance)
        require(
            advance.op is ops.UnaryOpKind.ITER_NEXT
            and start.op is ops.UnaryOpKind.ITER_INIT
            and not start.is_async_iteration
            and not advance.is_async_iteration,
            "iterator",
        )
        copy = same_op(prev(consumer, start.operand_var), ir.IRCallStmt, start)
        require(copy.func_var in ("set", "list", "tuple") and len(copy.pos_args) == 1, "snapshot")
        self.primitive(consumer, copy, copy.func_var)
        key = copy.pos_args[0][0]
        require(key in consumer.global_vars, "non_global")
        return key, copy, advance

    def source_sink(self, consumer, call, copy, key):
        fn = self.source_function(consumer)
        rows = body(fn)
        require(len(rows) in (1, 2), "sink_body")
        loop = rows[-1]
        require(
            isinstance(loop, ast.For)
            and not loop.orelse
            and name(loop.target) == call.func_var
            and len(loop.body) == 1
            and isinstance(loop.body[0], ast.Expr),
            "sink_loop",
        )
        expr = loop.body[0].value
        require(
            isinstance(expr, ast.Call)
            and name(expr.func) == call.func_var
            and _span(expr) == _span(call),
            "sink_call",
        )
        args = [*expr.args, *(kw.value for kw in expr.keywords)]
        params = {a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)}
        require(
            all(
                name(a) in params and not self.writers.get((consumer.scope_id, name(a)))
                for a in args
            ),
            "sink_arguments",
        )
        if len(rows) == 2:
            assignment = rows[0]
            require(
                isinstance(assignment, ast.Assign)
                and len(assignment.targets) == 1
                and name(assignment.targets[0]) == name(loop.iter) == copy.target,
                "snapshot_copy",
            )
            source = assignment.value
        else:
            source = loop.iter
        require(
            isinstance(source, ast.Call)
            and name(source.func) == copy.func_var
            and len(source.args) == 1
            and name(source.args[0]) == key
            and _span(source) == _span(copy),
            "snapshot_identity",
        )

    def unique_root(self, module, key, copy):
        root = self.world.single(module, key)
        require(
            isinstance(root, ir.IRCallStmt)
            and not root.pos_args
            and root.func_var in ("set", "list"),
            "root",
        )
        self.primitive(module, root, root.func_var)
        tree = self.world.lens.modules[module.module_qualname]
        stmt = single(
            (
                s
                for s in tree.body
                if isinstance(s, ast.Assign) and len(s.targets) == 1 and name(s.targets[0]) == key
            ),
            "initializer",
        )
        require(
            isinstance(stmt.value, ast.Call)
            and name(stmt.value.func) == root.func_var
            and _span(stmt.value) == _span(root),
            "root_identity",
        )
        # A unique lexical storage cell with one append and one read. Refuse
        # aliases, mutation, replacement, imports by name and attribute access.
        uses = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == key]
        require(len(uses) == 3 and sum(isinstance(n.ctx, ast.Store) for n in uses) == 1, "escape")
        require(key not in (module.exported_all or ()), "exported")
        return root

    def registration(self, module, key, root):
        mutation = "add" if root.func_var == "set" else "append"
        tree = self.world.lens.modules[module.module_qualname]

        def possible():
            for node in tree.body:
                if not isinstance(node, ast.FunctionDef):
                    continue
                rows = body(node)
                if not 1 <= len(rows) <= 2 or not isinstance(rows[0], ast.Expr):
                    continue
                call = rows[0].value
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                if (
                    name(call.func.value) != key
                    or call.func.attr != mutation
                    or len(call.args) != 1
                ):
                    continue
                formal = name(call.args[0])
                if formal and not call.keywords:
                    yield node, call, formal

        node, expr, formal = single(possible(), "write_shape")
        rows = body(node)
        require(
            len(rows) == 1
            or (
                isinstance(rows[1], ast.Return)
                and (rows[1].value is None or name(rows[1].value) == formal)
            ),
            "write_effect",
        )
        qualname = module.module_qualname + "." + node.name
        fn = self.declaration(single(self.world.keys.get(qualname, ()), "registrar"))
        require(self.source_function(fn) is node and key in fn.global_vars, "global_identity")
        require(
            formal not in fn.cell_vars | fn.free_vars
            and not self.writers.get((fn.scope_id, formal)),
            "formal_shadow",
        )
        write = single(
            (s for s in fn.stmts if isinstance(s, ir.IRCallStmt) and _span(s) == _span(expr)),
            "write_span",
        )
        load = same_op(self.world.single(fn, write.func_var), ir.IRLoadAttr, write)
        require(
            load.attr_name == mutation
            and load.base_var == key
            and write.pos_args == ((formal, False),)
            and not write.kw_args,
            "write_binding",
        )
        return fn, write, formal

    def entered(self, target, after=None, *, physical=False):
        if target.kind is ir.ScopeKind.MODULE:
            return True
        for site in self.incoming.get(target.qualname, ()):
            if site not in self.world.layout:
                continue
            caller, call = self.world.layout[site]
            if not isinstance(call, ir.IRCallStmt) or site in caller.compiler_only_dispatch_ids:
                continue
            if not self.guards.live(caller, call):
                continue
            if after is not None and not self.guards.in_order(caller, site, *after):
                continue
            if self.reader.safe(caller) and caller.module_qualname not in self.facts.polluted:
                if not physical or self.auth.entered(target, site=site):
                    return True
        return False

    def channel(self, consumer, sink, local):
        self.checked(consumer)
        require(sink.stmt_id not in self.facts.closed, "closed")
        key, copy, advance = self.trace_iteration(consumer, sink, local)
        require(self.entered(consumer), "inactive")
        self.source_sink(consumer, sink, copy, key)
        module = self.checked(self.modules[consumer.module_qualname])
        root = self.unique_root(module, key, copy)
        registrar, write, formal = self.registration(module, key, root)
        holder = self.guards.restoration(module, root, key)
        return Registration(
            module, root, registrar, write, formal, consumer, copy, advance, sink, holder
        )

    def actual(self, producer, stmt, raw):
        writes = self.writers.get((producer.scope_id, raw), ())
        definition = single((st for st in writes if isinstance(st, ir.IRFuncDef)), "definition")
        require(
            not definition.is_async
            and not definition.is_generator
            and not definition.is_coroutine
            and definition.stmt_id < stmt.stmt_id
            and raw not in producer.cell_vars | producer.free_vars,
            "function_identity",
        )
        require(producer.kind in (ir.ScopeKind.MODULE, ir.ScopeKind.FUNCTION), "method")

        def desc(n):
            return ids.make_var_slot_desc(producer.scope_id, n)

        original = None
        if definition.decorator_vars:
            require(
                definition.decorator_vars == (stmt.func_var,)
                and stmt.target == raw
                and len(writes) == 2
                and writes[-1] is stmt
                and producer.stmts.index(definition) + 1 == producer.stmts.index(stmt),
                "stacked",
            )
            original = self.reader.read(desc(decorator_stage(definition.stmt_id, 0)))
        else:
            require(len(writes) == 1, "rebinding")
        if original is None:
            original = self.reader.read(desc(raw))
        require(original is not None and original[1], "actual")
        # The destination contributes a signature, never a body value.
        target = self.declaration(self.units.get(definition.child_scope_id))
        require(
            target.parent_scope_id == producer.scope_id and target.kind is ir.ScopeKind.FUNCTION,
            "target",
        )
        return definition, target, original

    def event(self, route, site):
        require(site in self.world.layout, "unmapped")
        producer, stmt = self.world.layout[site]
        self.checked(producer)
        require(self.entered(producer) and self.guards.live(producer, stmt), "inactive_producer")
        require(self.entered(route.consumer, (producer, site)), "registration_order")
        require(
            isinstance(stmt, ir.IRCallStmt) and site not in producer.compiler_only_dispatch_ids,
            "synthetic",
        )
        r = route.dispatcher
        called = self.reader.read(ids.make_call_target_slot_desc(site))
        require(
            called and any(self.reader.function(i, r) for i in called[1]), "registration_target"
        )
        bound = signature(r, stmt)
        raw = single((src for src, dst in bound if dst == route.formal), "actual_binding")
        definition, target, (slot, actual) = self.actual(producer, stmt, raw)
        formal = self.reader.formal(r, route.formal, site)
        require(formal and formal[1], "formal")
        token = single(
            (a for a in actual if a in formal[1] and self.reader.function(a, target)), "token"
        )
        signature(target, route.sink)
        epochs = self.guards.lifetime(route.restoration, producer, stmt)
        self.count["registry_argument_checks"] += 2
        path = (
            Step(definition.stmt_id, "function", target.qualname),
            Step(site, "register", r.qualname),
            Step(route.root.stmt_id, "registry", route.root.target),
            Step(route.write.stmt_id, "insert", route.formal),
            *epochs,
            Step(route.copy.stmt_id, "snapshot", route.copy.func_var),
            Step(route.advance.stmt_id, "iterate", route.root.target),
            Step(route.sink.stmt_id, "invoke", target.qualname),
        )
        proof = Origin(slot, definition.stmt_id, None, path)
        value = Receiver(target.qualname, token, "function")
        event = Event(
            route.sink.stmt_id, route.consumer.scope_id, target.scope_id, "registry", value, proof
        )
        if (self.auth.registered(site, r, raw, slot)
                and self.entered(route.consumer, (producer, site), physical=True)):
            return event
        self.count["registry_conditional"] += 1
        return limited(event)

    def sinks(self):
        for unit, stmt in self.world.layout.values():
            if not isinstance(stmt, ir.IRCallStmt) or unit.kind is not ir.ScopeKind.FUNCTION:
                continue
            if stmt.stmt_id in unit.compiler_only_dispatch_ids:
                continue
            local = self.world.single(unit, stmt.func_var)
            if isinstance(local, ir.IRCopyVar):
                prev = self.world.single(unit, local.source)
                if isinstance(prev, ops.IRUnaryOp) and prev.op is ops.UnaryOpKind.ITER_NEXT:
                    yield unit, stmt, local

    def run(self, limit=64):
        checked = 0
        for u, sink, local in self.sinks():
            self.count["registry_channels_checked"] += 1
            try:
                channel = self.channel(u, sink, local)
            except Refused as exc:
                self.count["registry_skip_" + str(exc)] += 1
                continue
            self.count["registry_channels"] += 1
            for site in sorted(self.incoming.get(channel.dispatcher.qualname, ())):
                if checked >= limit:
                    self.count["registry_cap"] += 1
                    return
                checked += 1
                self.count["checks"] += 1
                self.count["registry_checks"] += 1
                try:
                    event = self.event(channel, site)
                except Refused as exc:
                    self.count["registry_skip_" + str(exc)] += 1
                    continue
                key = event.site, event.target
                current = self.table.events.get(key)
                if current is None or not current.exact:
                    self.table.events[key] = event
                    self.count["registry_events"] += 1


def supplement(ctx, table):
    """Call inside the existing revision check, immediately after Search.run."""
    if not ctx.s._budget_exhausted:
        Registry(table, Reader(ctx)).run()
