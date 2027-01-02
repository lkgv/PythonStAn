"""Resolve a class-body same-name alias via Python's global-name fallback.

For class Holder with a first binding Factory = Factory, the right side
reads the already executed module declaration. A copier using an empty
class-local slot for both operands loses that class object. Recover only
positive initialization calls at an open statement with a real lookup
receiver, a current class token and a conventional type.__call__ path.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.registry_guard_v31 import Refused, name, require, single
from pythonstan.tcb_core.gates.witness_reaching_v31 import limited
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_receiver_escape_v31 import local_until
from pythonstan.tcb_core.gates.witness_receiver_guard_v31 import HOOKS, header, stable
from pythonstan.tcb_core.gates.witness_registry_v31 import Reader, Registry
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.lattice import intern_table as ids


def aliases(lens):
    for mod, tree in lens.modules.items():
        declarations = {}
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for stmt in node.body:
                if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                    continue
                key = name(stmt.targets[0])
                if key and key == name(stmt.value) and key in declarations:
                    yield mod, declarations[key], node, stmt
            declarations[node.name] = node


def roots(fn):
    args = (*fn.args.posonlyargs, *fn.args.args)
    return args[0].arg if args else None


def name_load(expr, key, so):
    return isinstance(expr, ast.Attribute) and expr.attr == key and name(expr.value) == so


def direct_calls(holder, key):
    for fn in holder.body:
        if not isinstance(fn, ast.FunctionDef) or fn.decorator_list:
            continue
        raw = roots(fn)
        if not raw:
            continue
        for node in ast.walk(fn):
            if isinstance(node, ast.Call) and name_load(node.func, key, raw):
                yield fn, node, raw


@dataclass(frozen=True, slots=True)
class Alias:
    module: ir.IRScopeUnit
    holder: ir.IRScopeUnit
    target: ir.IRScopeUnit
    definition: ir.IRClassDef
    assignment: ir.IRCopyVar
    key: str
    token: int


class AliasReader(Reader):
    def denotes(self, token, target):
        atom = self.s._intern.get_atom(token)
        return atom.kind is ids.AtomKind.CLASS and atom.qualname == target.qualname


def restricted_namespace(root, key):
    for node in ast.walk(root):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            require(key not in node.names, "global")
        if isinstance(node, ast.ImportFrom):
            require(not any(alias.name == "*" for alias in node.names), "star")
        if isinstance(node, ast.Call):
            method = name(node.func) or getattr(node.func, "attr", "")
            require(
                method not in ("exec", "eval", "globals", "locals", "vars"), "dynamic_namespace"
            )


class AliasProof:
    def __init__(self, registry):
        self.r = registry
        self.w = registry.world
        self.ev = registry.facts
        self.read = registry.reader
        self.count = registry.count
        self.guards = registry.guards

    def class_entry(self, module, node):
        cls = self.r.checked(self.w.classes.get(module.module_qualname + "." + node.name))
        require(self.w.lineage_ok(cls.qualname), "lineage")
        stmt = self.w.single(module, node.name)
        require(
            isinstance(stmt, ir.IRClassDef)
            and stmt.child_scope_id == cls.scope_id
            and _span(stmt) == _span(node),
            "declaration",
        )
        require(
            not stmt.decorator_vars
            and stmt.metaclass_var is None
            and not stmt.keyword_vars
            and not stmt.is_dataclass
            and not stmt.is_enum,
            "class_hook",
        )
        require(
            not node.decorator_list
            and not node.keywords
            and cls.parent_scope_id == module.scope_id,
            "class_scope",
        )
        blocked = (*HOOKS, "__slots__")
        for base in self.w.order(cls.qualname):
            self.r.declaration(self.w.classes[base])
            for symbol in blocked:
                require(
                    symbol not in self.w.index.writes.get(base, ())
                    and (base, symbol) not in self.guards.replacements,
                    "lookup_hook",
                )
        return cls, stmt

    def source(self, mod, definition, holder, entry):
        module = self.r.checked(self.r.modules.get(mod))
        key = definition.name
        self.guards.index()
        require(not self.guards.mutable_code, "code")
        require(not key.startswith("__") and mod not in self.guards.exposed, "module_alias")
        require(
            (mod, key) not in self.guards.replacements and ("*", key) not in self.guards.impure,
            "patched",
        )
        require(
            not any(isinstance(s, ir.IRStoreAttr) for _, s in self.guards.external.get(key, ())),
            "other_write",
        )
        cls, decl = self.class_entry(module, definition)
        owner, head = self.class_entry(module, holder)
        stable(self.r, owner, (*HOOKS, key))
        stable(self.r, cls, (*HOOKS, "__init__"))
        require(
            decl.stmt_id < head.stmt_id and definition.end_lineno < holder.lineno,
            "declaration_order",
        )
        require(
            all(
                key not in self.w.index.writes.get(c, ()) for c in self.w.order(owner.qualname)[1:]
            ),
            "inherited",
        )
        require((owner.qualname, key) not in self.guards.replacements, "class_override")
        module_body = self.w.lens.modules[mod].body
        require(definition in module_body and holder in module_body, "module_definition")
        for st in module_body[: module_body.index(holder)]:
            for item in header(st):
                restricted_namespace(item, key)
        for st in holder.body:
            for item in header(st):
                restricted_namespace(item, key)
        for base in self.w.order(owner.qualname):
            for st in self.w.lens.classes[base].body:
                if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for n in ast.walk(st):
                        if isinstance(n, ast.Call):
                            action = name(n.func) or getattr(n.func, "attr", "")
                            require(
                                action
                                not in (
                                    "setattr",
                                    "delattr",
                                    "__setattr__",
                                    "__delattr__",
                                    "__getattribute__",
                                    "vars",
                                    "exec",
                                    "eval",
                                ),
                                "dynamic_receiver",
                            )
                        if isinstance(n, ast.Attribute):
                            require(
                                n.attr != "__dict__" or name(n.value) != roots(st), "dynamic_dict"
                            )
        local = self.w.single(owner, key)
        require(
            isinstance(local, ir.IRCopyVar)
            and local.target == local.source == key
            and _span(local) == _span(entry.value),
            "same_name_copy",
        )
        require(self.read.namespace(module, key) == ("CLASS", cls.qualname), "class_token")
        global_slot = self.read.read(ids.make_var_slot_desc(module.scope_id, key))
        require(global_slot and len(global_slot[1]) == 1, "global_slot")
        token = next(iter(global_slot[1]))
        require(self.read.denotes(token, cls), "class_identity")
        slot = self.read.read(ids.make_var_slot_desc(owner.scope_id, key))
        require(not slot or all(t == token for t in slot[1]), "conflicting_class_cell")
        return Alias(module, owner, cls, decl, local, key, token)

    def member(self, owner, key):
        member = self.w.member(owner.qualname, key)
        require(
            member
            and member.binding == "method"
            and not member.guarded
            and member.scope.parent_scope_id == owner.scope_id,
            "method",
        )
        self.r.declaration(member.scope)
        info = self.w.lens.defs.get(member.scope.qualname)
        require(
            info and isinstance(info.node, ast.FunctionDef) and not info.node.decorator_list,
            "decorator",
        )
        require(
            not any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(info.node)),
            "generator",
        )
        return member, info.node

    def active(self, source, host, raw):
        spare = None
        for slot, i, cls, site in sorted(self.ev.anchors.get(var(host.scope_id, raw), ())):
            if cls != source.holder.qualname or self.ev.allocations.get((site, cls)) != i:
                continue
            if (site, cls) not in self.ev.exact:
                continue
            try:
                field = self.read.read(ids.make_field_slot_desc(i, source.key))
                if field and any(token != source.token for token in field[1]):
                    continue
            except Refused:
                continue
            if self.r.auth.root(var(host.scope_id, raw), slot, i, cls, site):
                return slot, i, site, True
            spare = slot, i, site, False
        if spare:
            return spare
        raise Refused("receiver")

    def derive(self, source, fn, expr, raw):
        member, node = self.member(source.holder, fn.name)
        require(node is fn, "owner_method")
        local_until(fn, raw, expr)
        host = self.r.checked(member.scope)
        require(not self.w.binding.get((host.scope_id, raw)), "receiver_write")
        call = single(
            (s for s in host.stmts if isinstance(s, ir.IRCallStmt) and _span(s) == _span(expr)),
            "call",
        )
        require(
            call.stmt_id not in self.ev.closed
            and call.stmt_id not in host.compiler_only_dispatch_ids
            and self.guards.live(host, call),
            "site",
        )
        load = self.w.single(host, call.func_var)
        require(
            isinstance(load, ir.IRLoadAttr)
            and _span(load) == _span(expr.func)
            and load.base_var == raw
            and load.attr_name == source.key
            and load.stmt_id < call.stmt_id,
            "load",
        )
        for desc in (
            ids.make_var_slot_desc(host.scope_id, call.func_var),
            ids.make_call_target_slot_desc(call.stmt_id),
        ):
            value = self.read.read(desc)
            require(not value or all(t == source.token for t in value[1]), "competing_callee")
        slot, obj, site, physical = self.active(source, host, raw)
        initializer, _ = self.member(source.target, "__init__")
        self.count["alias_argument_checks"] += 1
        require(bind(initializer, call, None, arguments(call)) is not None, "arguments")
        path = (
            Step(site, "allocate", source.holder.qualname),
            Step(source.definition.stmt_id, "class", source.target.qualname),
            Step(source.assignment.stmt_id, "class_global", source.key),
            Step(load.stmt_id, "load", source.key),
            Step(call.stmt_id, "construct", source.target.qualname),
            Step(call.stmt_id, "initialize", initializer.scope.qualname),
        )
        proof = Origin(slot, site, None, path)
        event = Event(
            call.stmt_id,
            host.scope_id,
            initializer.scope.scope_id,
            "class_alias_init",
            Receiver(source.holder.qualname, obj),
            proof,
        )
        if (physical and self.r.auth.receiver_load(host, load, obj)
                and self.r.auth.member(source.holder.qualname, source.key)
                and self.r.auth.member(source.target.qualname, "__init__")):
            return event
        self.count["alias_conditional"] += 1
        return limited(event)

    def run(self, limit=64):
        checked = 0
        for mod, target, holder, assignment in aliases(self.w.lens):
            calls = list(direct_calls(holder, target.name))
            if not calls:
                continue
            self.count["alias_channels_checked"] += 1
            try:
                source = self.source(mod, target, holder, assignment)
            except Refused as e:
                self.count["alias_skip_" + str(e)] += 1
                continue
            self.count["alias_channels"] += 1
            for fn, expr, raw in calls:
                if checked >= limit:
                    self.count["alias_cap"] += 1
                    return
                checked += 1
                self.count["checks"] += 1
                self.count["alias_checks"] += 1
                try:
                    event = self.derive(source, fn, expr, raw)
                except Refused as e:
                    self.count["alias_skip_" + str(e)] += 1
                    continue
                key = event.site, event.target
                prior = self.r.table.events.get(key)
                if not prior or not prior.exact:
                    self.r.table.events[key] = event
                    self.count["alias_events"] += 1


def supplement(ctx, table):
    if not ctx.s._budget_exhausted:
        AliasProof(Registry(table, AliasReader(ctx))).run()
