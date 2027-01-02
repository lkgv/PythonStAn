"""Positive use of a module-level instance through a signed name or import.

This pass owns no solver transfer. A source name or open slot can nominate
a use. Only the checked declaration, physical allocation, actual copies,
live ingress and normal argument binding together support a certificate.
The original residual ports stay on every operand.
"""

from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import demand_entry_v31 as entries
from pythonstan.tcb_core.gates import demand_names_v31 as names
from pythonstan.tcb_core.gates import demand_packing_v31 as packing
from pythonstan.tcb_core.gates import demand_sites_v31 as sites
from pythonstan.tcb_core.gates import interference_v31 as interference
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates import property_order_v31 as mro
from pythonstan.tcb_core.gates import replay_entry_v31 as replay
from pythonstan.tcb_core.gates import verified_reflection_v31 as reflection
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_reaching_v31 import Authority
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
)
from pythonstan.tcb_core.lattice import intern_table as ids


@dataclass(frozen=True, slots=True)
class Link:
    unit: ir.IRScopeUnit
    key: str
    writer: ir.IRStmt
    slot: ids.SlotId


def _assignment(ctx, link):
    for statement in ctx.lens.modules[link.unit.qualname].body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=key)], value=value):
                pass
            case ast.AnnAssign(target=ast.Name(id=key), value=value) if value:
                pass
            case _:
                continue
        if key == link.key and _span(value) == _span(link.writer):
            return value
    raise Refused


def _origin(ctx, mod, key, trail=()):
    """Walk the source bindings independently of the installed copy edges."""
    require(len(trail) < 16 and (mod, key) not in trail)
    unit = ctx.module.get(mod)
    require(unit and mod in ctx.lens.modules and key in unit.local_vars)
    op = ctx.single(unit, key)
    require(isinstance(op, (ir.IRCallStmt, ir.IRImportStmt, ir.IRCopyVar)))
    slot = ctx.slots._slot_map.get(ids.make_var_slot_desc(unit.scope_id, key))
    require(slot is not None)
    link = Link(unit, key, op, slot)
    if isinstance(op, ir.IRCallStmt):
        require(op.target == key and isinstance(_assignment(ctx, link), ast.Call))
        return (link,)
    if isinstance(op, ir.IRImportStmt):
        require(op.target_var == key)
        source, name = names._import(ctx, unit, op)
        require(name is not None and source != mod)
    else:
        node = _assignment(ctx, link)
        require(isinstance(node, ast.Name) and node.id == op.source and not op.may_read_unbound)
        source, name = mod, op.source
    path = _origin(ctx, source, name, (*trail, (mod, key)))
    return (*path, link)


def _prefix(ctx, unit, before, ingress=None):
    """Exclude prefixes the native may-analysis can visit despite a fatal statement.

    This is a straight-line support check, not execution of the program. In
    particular, a missing local, an arbitrary calculation, an unconditional
    exit or a literal used as a callee cannot support the next statement.
    """
    module = ctx.module[unit.module_qualname]
    bound = set(dir(builtins)) | {"__name__", "__doc__", "__file__", "__package__"}
    if unit is module:
        body = ctx.lens.modules[unit.qualname].body
    else:
        body = (
            ctx.lens.classes[unit.qualname].body
            if unit.kind is ir.ScopeKind.CLASS
            else sites.function(ctx, unit).body
        )
        for key in module.local_vars & unit.global_vars:
            op = ctx.single(module, key)
            if op and (ingress is None or _span(op)[2:] <= _span(ingress)[:2]):
                bound.add(key)
        if unit.param_sig is not None:
            bound -= unit.local_vars
            bound.update(ctx.s._parameters(unit.param_sig))
    noncallable = set()
    for stmt in body:
        if before is not None and _span(stmt)[2:] > _span(before)[:2]:
            break
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not isinstance(stmt, ast.ClassDef):
                for default in (*stmt.args.defaults, *stmt.args.kw_defaults):
                    if default is not None:
                        require(
                            all(
                                not isinstance(n, ast.Name) or n.id in bound
                                for n in ast.walk(default)
                            )
                        )
            bound.add(stmt.name)
            continue
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for item in stmt.names:
                bound.add(item.asname or item.name.partition(".")[0])
            continue
        if isinstance(stmt, (ast.Pass, ast.Global)):
            continue
        require(isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign)))
        if not stmt.value:
            continue
        for node in ast.walk(stmt.value):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                require(node.id in bound)
            elif isinstance(node, ast.Call):
                require(isinstance(node.func, (ast.Name, ast.Attribute)))
                if isinstance(node.func, ast.Name):
                    require(node.func.id not in noncallable)
                    owner = module if node.func.id in unit.global_vars else unit
                    require(
                        not isinstance(
                            ctx.single(owner, node.func.id), (ir.IRAssignConst, ir.IRAllocObj)
                        )
                    )
            elif isinstance(node, (ast.BinOp, ast.Await, ast.NamedExpr, ast.Lambda)):
                raise Refused
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            for target in stmt.targets if isinstance(stmt, ast.Assign) else (stmt.target,):
                if isinstance(target, ast.Name):
                    bound.add(target.id)
                    if (
                        isinstance(
                            stmt.value, (ast.Constant, ast.List, ast.Dict, ast.Tuple, ast.Set)
                        )
                        or isinstance(stmt.value, ast.Name)
                        and stmt.value.id in noncallable
                    ):
                        noncallable.add(target.id)


def _initializer(ctx, order, site):
    """Require a productive ordinary initializer on this constructor edge."""
    for name in order:
        cls = ctx.signed(name)
        require(cls and cls.scope_id in ctx.class_nodes)
        _, declaration = ctx.class_nodes[cls.scope_id]
        _prefix(ctx, cls, None, declaration)
    init = mro.member(ctx, order, "__init__", "method")
    if not init:
        return ()
    unit = init.target
    fn = sites.function(ctx, unit)
    params = ctx.s._parameters(unit.param_sig)
    first = entries.first(unit)
    for statement in fn.body:
        match statement:
            case (
                ast.Pass()
                | ast.Expr(value=ast.Constant())
                | ast.Return(value=None | ast.Constant(value=None))
            ):
                continue
            case ast.Assign(
                targets=[ast.Attribute(value=ast.Name(id=base), attr=key)], value=value
            ):
                require(first == base and not key.startswith("__"))
                require(all(key not in ctx.s._descriptors.writes.get(q, ()) for q in order))
                require(
                    isinstance(value, ast.Constant)
                    or isinstance(value, ast.Name)
                    and value.id in params
                )
            case _:
                raise Refused
    return ((unit.scope_id, replay.bit(ctx, unit), site),)


def _cache_writes(tree, imports):
    """A direct constant write poisons that name. An escaped cache can affect any."""
    parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    systems = {n for n, v in imports.items() if v == "sys"}
    caches = {n for n, v in imports.items() if v == "sys.modules"}
    for alias, parent in parents.items():
        if isinstance(alias, ast.alias):
            if isinstance(parent, ast.Import) and alias.name == "sys":
                systems.add(alias.asname or "sys")
            elif (
                isinstance(parent, ast.ImportFrom)
                and parent.module == "sys"
                and alias.name == "modules"
            ):
                caches.add(alias.asname or "modules")
    for node, parent in parents.items():
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if node.id in systems and isinstance(
                parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr)
            ):
                yield None
            if node.id not in caches:
                continue
        elif isinstance(node, ast.Attribute):
            system = isinstance(node.value, ast.Name) and node.value.id in systems
            if system and node.attr in {"meta_path", "path_hooks", "path_importer_cache"}:
                yield None
            if node.attr != "modules":
                continue
            write = isinstance(parent, ast.Subscript) and not isinstance(parent.ctx, ast.Load)
            if not system and not write:
                continue
        else:
            continue
        if isinstance(parent, ast.Subscript) and parent.value is node:
            if not isinstance(parent.ctx, ast.Load):
                yield parent.slice.value if isinstance(parent.slice, ast.Constant) else None
        elif isinstance(parent, ast.Attribute):
            call = parents[parent]
            if not isinstance(call, ast.Call) or call.func is not parent:
                yield None
            elif parent.attr in {"pop", "setdefault", "__setitem__", "__delitem__"}:
                arg = call.args[0] if call.args else None
                yield arg.value if isinstance(arg, ast.Constant) else None
            elif parent.attr not in {"get", "keys", "values", "items", "copy"}:
                yield None
        elif not isinstance(parent, ast.Compare):
            yield None


def _imports(ctx):
    """Top-level dependencies and writes to the import cache, indexed once."""
    if hasattr(ctx, "callable_imports"):
        return ctx.callable_imports
    graph, replaced = {}, set()
    for mod, tree in ctx.lens.modules.items():
        deps = set()
        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                deps.update(a.name for a in stmt.names)
            elif isinstance(stmt, ast.ImportFrom):
                try:
                    source = names._absolute(ctx, mod, stmt)
                except Refused:
                    continue
                deps.add(source)
                deps.update(source + "." + a.name for a in stmt.names)
        graph[mod] = deps.intersection(ctx.module)
        replaced.update(_cache_writes(tree, ctx.lens.imports[mod]))
    ctx.callable_imports = graph, replaced
    return graph, replaced


def _stable_import(ctx, source, dest):
    """Exclude cycles that could read a partially initialized namespace."""
    graph, replaced = _imports(ctx)
    require(replaced.isdisjoint({source, dest, None}))
    require(ctx.s._attribute_writes.isdisjoint({"__import__", "modules", "meta_path"}))
    pending, seen = [source], set()
    while pending:
        mod = pending.pop()
        require(mod != dest)
        if mod not in seen:
            seen.add(mod)
            pending.extend(graph.get(mod, ()))


def _copies(ctx, links, ident, watch, count):
    """Pin each physical copy, including a native shortcut over re-exports.

    A project instance import emits COPY, EXT_OPEN_TOP and UNRESOLVED_CONFIG
    at that same signed site. Neither residual is a producer of the positive
    instance. A foreign port, concrete alternative or heuristic fails closed
    for this certificate, keeping the underlying points-to set unchanged.
    """
    seen = set()
    previous = None
    imports = False
    allocation = links[0].writer.stmt_id
    for link in links:
        key, unit, op, slot = link.key, link.unit, link.writer, link.slot
        _, blocked = names._module(ctx, unit.qualname)
        require(key not in blocked and not key.startswith("__"))
        require(unit.qualname + "." + key not in ctx.module)
        require(sites.variable(ctx, unit, key) == slot)
        sites.position(ctx, unit, op)
        value = ctx.read(slot, watch)
        if value.v_heur or len(value.v_exact) != 1 or not value.v_exact.contains(ident):
            count["callable_mixed"] += 1
            raise Refused
        src = ctx.s._native_method_copy_source(slot)
        if previous is None:
            require(src is not None and src == ctx.anchor(op))
            allowed = {ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, allocation)}
        elif isinstance(op, ir.IRImportStmt):
            require(src in seen)
            _stable_import(ctx, previous.unit.qualname, unit.qualname)
            _prefix(ctx, previous.unit, None)
            imports = True
            allowed = {
                ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, op.stmt_id),
                ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_CONFIG, op.stmt_id),
            }
        else:
            require(src == previous.slot and previous.unit is unit)
            sites.before(ctx, unit, previous.writer, op)
            allowed = set()
        prior = watch[src].omega_open if previous else ()
        if previous and not prior.issubset(value.omega_open):
            count["callable_unmatched_omega"] += 1
            raise Refused
        for p in value.omega_open:
            if p not in prior and ctx.slots.get_port(p) not in allowed:
                count["callable_unmatched_omega"] += 1
                raise Refused
        seen.add(slot)
        previous = link
    return imports


def _namespace(ctx, links, order, watch, unit):
    """A store can replace a module variable even from a different module."""
    keys = {link.key for link in links}
    keys.update({"__import__", "modules", "meta_path", "path_hooks", "path_importer_cache"})
    modules = {link.unit.qualname for link in links}
    keys.add(unit.qualname.removeprefix(unit.module_qualname + ".").partition(".")[0])
    interference.integrity._mutations(ctx, modules, keys, order, watch, True)
    for key in keys:
        if key in ctx.s._attribute_writes or key in interference.guard.source_stores(ctx):
            for store in interference.guard._stores(ctx, key):
                owner, _ = ctx.by_stmt[store.stmt_id]
                interference.guard._separate(ctx, store, order, watch, strict=True)
                slot = families.existing_slot(ctx, owner, store.base_var)
                for t in ctx.read(slot, watch).v_exact:
                    atom = ctx.slots.get_atom(t)
                    require(atom.kind is not ids.AtomKind.MODULE or atom.qualname not in modules)


def _allocation(auth, links, token, cls, watch, count, unit):
    ctx = auth.ctx
    root = links[0]
    imported = _copies(ctx, links, token, watch, count)
    count["callable_copies_checked"] += 1
    require(auth.allocation(root.writer.stmt_id, token, cls))
    receiver = BoundArgument(watch[root.slot], (root.slot,))
    physical = entries.physical(ctx, receiver, watch)
    require(physical.allocation is root.writer and physical.instance == token)
    ctor = sites.constraint(ctx, root.unit, root.writer)
    require(ctor.dst_slot == physical.anchor)
    factory = sites.variable(ctx, root.unit, root.writer.func_var)
    require(ctx.s._native_method_copy_source(ctor.src_slot) == factory)
    require(sites.read(ctx, factory, watch) == watch[ctor.src_slot])
    require(watch[physical.anchor] == watch[root.slot])
    require(physical.order == auth.w.order(cls))
    count["callable_allocations_checked"] += 1
    _namespace(ctx, links, physical.order, watch, unit)
    interference.member(ctx, physical.order, "__call__", watch)
    method = mro.member(ctx, physical.order, "__call__", "method")
    require(method and not auth.w.member(cls, "__getattribute__"))
    sites.function(ctx, method.target)
    owner = ctx.signed(method.owner)
    slot = sites.variable(ctx, owner, "__call__")
    ident = sites.atom(ctx, slot, watch)
    require(
        ctx.slots.get_atom(ident)
        == ids.AtomDescriptor(ids.AtomKind.FUNCTION, method.target.qualname)
    )
    return physical, method.target, imported


def _imported_entry(auth, unit, host, call):
    """The caller may itself have imported the function from the consumer."""
    ctx, watch = auth.ctx, {}
    sites.clean(ctx, unit, call.stmt_id)
    sites.function(ctx, unit)
    require(unit.parent_scope_id == ctx.module[unit.module_qualname].scope_id)
    require(auth.entered(unit, site=call.stmt_id))
    node = sites.syntax(ctx, host, call)
    require(isinstance(node.func, ast.Name) and node.func.id == call.func_var)
    imp = ctx.single(host, call.func_var)
    require(isinstance(imp, ir.IRImportStmt))
    sites.before(ctx, host, imp, call)
    mod, key = names._import(ctx, host, imp)
    require(mod == unit.module_qualname and key and unit.qualname == mod + "." + key)
    _stable_import(ctx, mod, host.qualname)
    _prefix(ctx, ctx.module[mod], None)
    item = sites.constraint(ctx, host, call)
    source = sites.variable(ctx, host, call.func_var)
    require(ctx.s._native_method_copy_source(item.src_slot) == source)
    for owner, raw in ((host, call.func_var), (ctx.module[mod], key)):
        _, blocked = names._module(ctx, owner.qualname)
        require(raw not in blocked and raw not in ctx.s._attribute_writes)
        ident = sites.atom(ctx, sites.variable(ctx, owner, raw), watch)
        require(
            ctx.slots.get_atom(ident) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, unit.qualname)
        )
        require(sites.atom(ctx, item.src_slot, watch) == ident)
    sites.edge(ctx, host, call, unit.qualname)
    active = packing.bind(ctx, host, call, unit, None, watch)
    return entries.Entry(active, (call.stmt_id,), watch)


def _paths(auth, inbox, unit):
    yield from replay.paths(inbox, unit)
    for site in sorted(inbox.incoming.get(unit.qualname, ()))[:32]:
        host, call = auth.ctx.by_stmt[site]
        if (
            host.kind is ir.ScopeKind.MODULE
            and host.qualname != unit.module_qualname
            and isinstance(call, ir.IRCallStmt)
        ):
            try:
                yield _imported_entry(auth, unit, host, call)
            except Refused:
                pass


def _active(auth, link, unit, call, entry, watch):
    ctx = auth.ctx
    host, ingress = ctx.by_stmt[entry.sites[0]]
    require(host.kind is ir.ScopeKind.MODULE)
    if host is link.unit:
        sites.before(ctx, host, link.writer, ingress)
        for earlier in host.stmts[: sites.position(ctx, host, link.writer)]:
            if isinstance(earlier, ir.IRCallStmt):
                require((earlier.stmt_id, unit.qualname) not in auth.ev.exact)
        _prefix(ctx, unit, call, ingress)
    else:
        require(
            len(entry.sites) == 1
            and isinstance(ctx.single(host, ingress.func_var), ir.IRImportStmt)
        )
        _prefix(ctx, unit, call)
    routes = reflection.routes(ctx, entry)
    actors = []
    for uid, bit, site in routes:
        caller, op = ctx.by_stmt[site]
        require(isinstance(op, ir.IRCallStmt))
        _prefix(ctx, caller, op, ingress if caller is not host else None)
        if bit != 1:
            require(auth.entered(ctx.s._scopes[uid], site=site))
        else:
            # replay._physical recovered a genuine module ingress. No joined
            # public value can stand in for the version selected by this call.
            require(caller is host and len(routes) == 1 and auth.live(caller, op))
        original = sites.variable(ctx, caller, op.func_var)
        anchor = sites.constraint(ctx, caller, op).src_slot
        require(ctx.s._native_method_copy_source(anchor) == original)
        require(sites.read(ctx, original, watch) == sites.read(ctx, anchor, watch))
        ident = sites.atom(ctx, original, watch, closed=False)
        require(auth.reaches(caller, op.func_var, op, ident))
        bound = ctx.slots.get_atom(ident)
        if bound.kind is ids.AtomKind.BOUND_METHOD:
            require(bound.receiver_atom is not None)
            actor = ctx.slots.get_atom(bound.receiver_atom)
            require(actor.kind is ids.AtomKind.INSTANCE and actor.alloc_stmt_id in ctx.by_stmt)
            order = auth.w.order(actor.class_qualname)
            require(order and order[0] == actor.class_qualname)
            actors.extend(_initializer(ctx, order, actor.alloc_stmt_id))
    require(entry.activation.target is unit)
    return routes + tuple(actors)


def _bind(ctx, unit, call, node, item, entry, target, link, watch):
    """Apply the normal native binder to the installed physical arguments."""
    values = (*node.args, *(kw.value for kw in node.keywords))
    raw = (*(k for k, _ in call.pos_args), *(k for _, k in call.kw_args))
    slots = (*(i for i, _ in item.pos_arg_slots), *(i for _, i in item.kw_arg_slots))
    require(len(values) == len(raw) == len(slots))
    for expr, name, slot in zip(values, raw, slots, strict=True):
        value = ctx.read(slot, watch)
        require(not value.v_heur and not value.omega_open and len(value.v_exact) == 1)
        if isinstance(expr, ast.Name) and name in ctx.s._parameters(unit.param_sig):
            actual = replay.current(ctx, unit, name, entry.activation, watch)
            require(actual.value == value)
        else:
            op = ctx.single(unit, name)
            require(isinstance(op, ir.IRAssignConst))
            sites.before(ctx, unit, op, call)
            obj = ctx.slots.get_atom(next(iter(value.v_exact)))
            require(obj.kind is packing._KINDS.get(type(op.lit_val)))
            require(type(obj.const_val) is type(op.lit_val) and obj.const_val == op.lit_val)
    receiver = BoundArgument(watch[link.slot], (link.slot,))
    plan = ctx.s._binder.bind_constraint_call(
        item,
        target.param_sig,
        watch.__getitem__,
        packing._defaults(ctx, target, watch),
        bound_self=receiver,
    )
    require(isinstance(plan, BindingPlan))
    require(dict(plan.named).get(entries.first(target)) is receiver)


def _event(ctx, unit, call, links, cls, target, physical=None, entry=None):
    path = [Step(links[0].writer.stmt_id, "allocation", cls)]
    for link in links[1:]:
        operation = "import" if isinstance(link.writer, ir.IRImportStmt) else "alias"
        path.append(Step(link.writer.stmt_id, operation, link.unit.qualname + "." + link.key))
    if entry:
        hosts = [ctx.by_stmt[s][0] for s in entry.sites[1:]]
        path.extend(
            Step(site, "ingress", host.qualname)
            for site, host in zip(entry.sites, (*hosts, unit), strict=True)
        )
    path.append(Step(call.stmt_id, "instance_call", target.qualname))
    proof = Origin(
        physical.anchor if physical else None,
        physical.allocation.stmt_id if physical else None,
        None,
        tuple(path),
    )
    receiver = Receiver(cls, physical.instance if physical else None)
    return Event(call.stmt_id, unit.scope_id, target.scope_id, "instance_call", receiver, proof)


def _verify(gate, auth, inbox, unit, call, links, token, cls, member):
    ctx, count, watch = gate.ctx, gate.table.count, {}
    fn = sites.function(ctx, unit)
    node = sites.syntax_only(ctx, unit, call)
    require(
        any(
            isinstance(s, (ast.Return, ast.Expr, ast.Assign, ast.AnnAssign)) and s.value is node
            for s in fn.body
        )
    )
    require(isinstance(node.func, ast.Name) and node.func.id == call.func_var)
    require(not member.guarded)
    item = replay.constraint(ctx, unit, call)
    source = links[-1].slot
    require(ctx.s._native_method_copy_source(item.src_slot) == source)
    count["callable_sites_checked"] += 1
    physical, target, imported = _allocation(auth, links, token, cls, watch, count, unit)
    initialized = _initializer(ctx, physical.order, physical.allocation.stmt_id)
    require(member.scope is target)
    anchor = ctx.read(item.src_slot, watch)
    if anchor.v_heur or anchor.v_exact != watch[source].v_exact:
        count["callable_mixed"] += 1
        raise Refused
    if anchor.omega_open != watch[source].omega_open:
        count["callable_unmatched_omega"] += 1
        raise Refused
    require(anchor == watch[source])
    count["callable_operands_checked"] += 1
    for entry in _paths(auth, inbox, unit):
        count["callable_entry_checks"] += 1
        live = {**watch, **entry.watch}
        try:
            routes = _active(auth, links[-1], unit, call, entry, live)
            count["callable_ingresses_checked"] += 1
            _bind(ctx, unit, call, node, item, entry, target, links[-1], live)
            event = _event(ctx, unit, call, links, cls, target, physical, entry)
            committed = gate.commit("ModuleCallable", event, live, routes + initialized)
        except Refused:
            count["callable_entry_refused"] += 1
            continue
        if committed:
            count["callable_admitted"] += 1
            count["callable_imported" if imported else "callable_global"] += 1
            if anchor.omega_open:
                count["callable_positive_alongside_omega"] += 1
                residual = {ctx.slots.get_port(p).site_stmt_id for p in anchor.omega_open}
                if physical.allocation.stmt_id in residual:
                    count["callable_omega_constructor"] += 1
                if any(
                    isinstance(x.writer, ir.IRImportStmt) and x.writer.stmt_id in residual
                    for x in links
                ):
                    count["callable_omega_import"] += 1
        else:
            count["callable_redundant"] += 1
        return
    count["callable_no_entry"] += 1
    raise Refused


def release(gate, plan):
    """Consider only a name referring outside a function to its own module."""
    table, ctx = gate.table, gate.ctx
    if table.stop or ctx.s._budget_exhausted:
        return
    count, start = table.count, process_time_ns()
    auth = inbox = None
    for unit, call in ctx.by_stmt.values():
        if (
            unit.kind is not ir.ScopeKind.FUNCTION
            or not isinstance(call, ir.IRCallStmt)
            or call.stmt_id in unit.compiler_only_dispatch_ids
            or not call.func_var.isidentifier()
            or call.func_var not in unit.global_vars
            or call.func_var in unit.local_vars | unit.free_vars
            or call.stmt_id in table.ev.closed
            or arguments(call) is None
        ):
            continue
        module = ctx.module.get(unit.module_qualname)
        if not module:
            continue
        key = ("v", module.scope_id, call.func_var)
        candidates = table.ev.anchors.get(key, ())
        if not candidates or len(candidates) > table.width:
            continue
        for slot, token, cls, site in candidates:
            if cls not in table.world.classes:
                continue
            member = table.world.member(cls, "__call__")
            if (
                not member
                or member.binding != "method"
                or bind(member, call, None, arguments(call)) is None
            ):
                continue
            event_key = call.stmt_id, member.scope.scope_id
            old = table.events.get(event_key)
            if old and old.exact:
                continue
            count["callable_candidates"] += 1
            try:
                links = _origin(ctx, module.qualname, call.func_var)
                require(links[-1].slot == slot and links[0].writer.stmt_id == site)
            except Refused:
                count["callable_binding_refused"] += 1
                continue
            if auth is None:
                auth = Authority(table.world, table.ev)
                inbox = entries.Entries(ctx, count)
            if unit.scope_id not in table.ev.visited and not auth.live(unit, call):
                count["callable_inactive"] += 1
                continue
            try:
                _verify(gate, auth, inbox, unit, call, links, token, cls, member)
            except Refused:
                count["callable_refused"] += 1
                if plan.conditional_events and old is None:
                    table.events[event_key] = _event(ctx, unit, call, links, cls, member.scope)
                    count["callable_downgraded"] += 1
    count["callable_cpu_ns"] += process_time_ns() - start
