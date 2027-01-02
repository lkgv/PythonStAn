"""Conditional class reads after a field provider's contribution hook.

The manager field, declaration, local hook and implementation are signed
independently. Calling the framework hook and choosing an optional branch are
open hypotheses. This never asserts that a descriptor instance was materialized.
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_constructor_paths_v31 import Catalog
from pythonstan.tcb_core.gates.witness_constructor_source_v31 import named
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_family_v31 import _first, norm
from pythonstan.tcb_core.gates.witness_lexical_v31 import _contents
from pythonstan.tcb_core.gates.witness_table_v31 import Event, Table, returned, var
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.lattice import intern_table as ids


@dataclass(frozen=True, order=True, slots=True)
class Address:
    scope: str
    span: tuple[int, int, int, int]
    model: str
    owner: str
    field: str
    provider: str
    target: str
    digest: str


@dataclass(frozen=True, slots=True)
class Installed:
    owner: str
    field: str
    provider: str
    descriptor: str
    getter: object
    wrapper: object
    constructor: int
    assignment: int
    install: int
    token_slots: tuple
    class_inputs: tuple
    path: tuple


@dataclass(frozen=True, slots=True)
class Offer:
    address: Address
    event: Event
    install: Installed
    inputs: tuple


def _unique(w, u):
    if not u or u.module_qualname in w.tainted or u.qualname in w.lens.ambiguous:
        return False
    if w.units.get(u.scope_id) is not u or w.keys.get(u.qualname) != [u]:
        return False
    return w.ctx is None or (w.ctx.s._scopes.get(u.scope_id) is u and w.ctx.signed(u.qualname) is u)


def _basis(w, u, st):
    if (
        not _unique(w, u)
        or st.stmt_id in u.compiler_only_dispatch_ids
        or st.span.file_path != u.file_path
    ):
        return False
    here = w.layout.get(st.stmt_id)
    if not here or here[0] is not u or here[1] is not st:
        return False
    if w.ctx is None:
        return True
    pair = w.ctx.by_stmt.get(st.stmt_id)
    return bool(pair and pair[0] is u and pair[1] is st)


def _ordinary(w, scope):
    """Reject deferred, decorated or replaced functions before using ordinary binding."""
    if not _unique(w, scope):
        return
    parent = w.units.get(scope.parent_scope_id)
    if not parent:
        return
    decl = w.single(parent, scope.qualname.rpartition(".")[2])
    if not isinstance(decl, ir.IRFuncDef) or decl.child_scope_id != scope.scope_id:
        return
    if decl.is_async or decl.is_generator or decl.is_coroutine or decl.decorator_vars:
        return
    if _basis(w, parent, decl):
        return decl


def _guard(tree):
    """Allow a single optional version branch. Its execution is never assumed."""
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            yield stmt, False
        elif isinstance(stmt, ast.If) and isinstance(stmt.test, ast.Compare) and not stmt.orelse:
            if not any(isinstance(v, ast.Name) for v in ast.walk(stmt.test)):
                continue
            if any(isinstance(v, (ast.Call, ast.NamedExpr)) for v in ast.walk(stmt.test)):
                continue
            for cls in stmt.body:
                if isinstance(cls, ast.ClassDef):
                    yield cls, True


def _altered(tree, label):
    """This conditional class can be absent from the ordinary class index."""
    aliases = {label}
    terms = tuple(ast.walk(tree))
    for _ in range(4):
        for node in terms:
            if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Name):
                continue
            if node.value.id in aliases:
                aliases.update(t.id for t in node.targets if isinstance(t, ast.Name))
    for node in terms:
        if (
            isinstance(node, ast.Attribute)
            and not isinstance(node.ctx, ast.Load)
            and isinstance(node.value, ast.Name)
            and node.value.id in aliases
        ):
            return True
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Name):
            key = getattr(node.func, "id", getattr(node.func, "attr", None))
            if (
                key in ("setattr", "delattr", "__setattr__", "__delattr__")
                and node.args[0].id in aliases
            ):
                return True
    return False


class Inventory:
    """Source-only inventory for the ordinary contribute_to_class protocol."""

    def __init__(self, w):
        self.w = w
        self.catalog = Catalog(w)
        self.i = self.catalog.i
        self.count = Counter()
        self.installed = {}
        hooks = {}
        for u, st, node in self.i.calls:
            if not named(node.func, "setattr"):
                continue
            if pair := self._hook(u, st, node):
                hooks[u.scope_id] = pair
        self.count["hooks"] = len(hooks)
        if not hooks:
            return
        for owner, u in w.classes.items():
            if owner not in self.i.units:
                continue
            for stmt in self.i.trees[u.scope_id].body:
                if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                    continue
                key = stmt.targets[0]
                if not isinstance(key, ast.Name) or not isinstance(stmt.value, ast.Call):
                    continue
                if field := self._declaration(u, key.id, stmt.value, hooks):
                    self.installed[owner, key.id] = field
        self.count["fields"] = len(self.installed)

    def _descriptor(self, mod, cls):
        """A module-level symbol may subclass a prior external import of its name."""
        w, i = self.w, self.i
        q = mod.qualname + "." + cls
        declaration = w.definitions.get(q)
        if not declaration or declaration[0] is not mod:
            return
        decl = declaration[1]
        owner = w.units[decl.child_scope_id]
        if decl.target_var != cls or decl.decorator_vars or not _basis(w, mod, decl):
            return
        matches = [
            (n, optional)
            for n, optional in _guard(i.trees[mod.scope_id])
            if n.name == cls and _span(n) == _span(decl) and i.valid(mod, n)
        ]
        if len(matches) != 1:
            return
        node, optional = matches[0]
        if node.keywords or node.decorator_list:
            return
        prior = w.binding.get((mod.scope_id, cls), ())
        trail = []
        if len(prior) == 2 and prior[1] is decl and isinstance(prior[0], ir.IRImportStmt):
            imp = prior[0]
            if imp.imported_symbol != cls or imp.target_var != cls or imp.relative_level:
                return
            if not imp.module_qualname or imp.module_qualname in i.mods:
                return
            if len(node.bases) != 1 or not named(node.bases[0], cls) or len(decl.base_vars) != 1:
                return
            base = w.single(mod, decl.base_vars[0])
            if not isinstance(base, ir.IRCopyVar) or base.source != cls or base.may_read_unbound:
                return
            if not imp.stmt_id < base.stmt_id < decl.stmt_id:
                return
            if _span(imp)[2:] > _span(node)[:2] or _span(base) != _span(node.bases[0]):
                return
            trail.extend(
                (
                    Step(imp.stmt_id, "prior_import", imp.module_qualname + "." + cls),
                    Step(base.stmt_id, "imported_base", q),
                )
            )
        elif len(prior) != 1 or prior[0] is not decl or node.bases:
            return
        if "__new__" in owner.local_vars or "__getattribute__" in owner.local_vars:
            return
        if (mod.qualname, cls) in i.global_changes or _altered(i.trees[mod.scope_id], cls):
            return
        if any(i.replaced(q, k) for k in ("__get__", "__new__", "__bases__", "__init__")):
            return
        getter = w.single(owner, "__get__")
        if (
            not isinstance(getter, ir.IRFuncDef)
            or getter.decorator_vars
            or getter.is_async
            or getter.is_generator
            or getter.is_coroutine
        ):
            return
        target = w.units[getter.child_scope_id]
        if (
            target.parent_scope_id != owner.scope_id
            or target.qualname != q + ".__get__"
            or not _unique(w, target)
        ):
            return
        if target.file_path != mod.file_path or owner.file_path != mod.file_path:
            return
        fns = [n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == "__get__"]
        if len(fns) != 1 or _span(fns[0]) != _span(getter) or fns[0].decorator_list:
            return
        if not _basis(w, owner, getter):
            return
        if not bind(Member(target, "method", True), None, None, ((None, None), ())):
            return
        trail.extend(
            (
                Step(decl.stmt_id, "optional_descriptor" if optional else "descriptor_class", q),
                Step(getter.stmt_id, "descriptor_method", target.qualname),
            )
        )
        return owner, target, tuple(trail)

    def _hook(self, u, op, node):
        w, i = self.w, self.i
        if (
            not u.qualname.endswith(".contribute_to_class")
            or not i.builtin(u, "setattr")
            or not _ordinary(w, u)
        ):
            return
        method = i.method(u)
        if (
            not method
            or method.binding != "method"
            or not bind(method, None, None, ((None, None), ()))
        ):
            return
        args = (*u.param_sig.posonly_params, *u.param_sig.pos_or_kw_params)
        if len(args) != 3 or any(w.binding.get((u.scope_id, k)) for k in args):
            return
        first, model, label = args
        body = i.trees[u.scope_id]
        if not any(isinstance(s, ast.Expr) and s.value is node for s in body.body):
            return
        mutations = [
            s
            for s in _contents(body)
            if isinstance(s, ast.Call)
            and isinstance(s.func, ast.Name)
            and s.func.id in ("setattr", "delattr")
            and s.args
            and named(s.args[0], model)
        ]
        if mutations != [node]:
            return
        if node.keywords or len(node.args) != 3:
            return
        if not named(node.args[0], model) or not named(node.args[1], label):
            return
        value = node.args[2]
        if (
            not isinstance(value, ast.Call)
            or value.keywords
            or len(value.args) != 1
            or not named(value.args[0], first)
        ):
            return
        if not isinstance(value.func, ast.Name) or value.func.id in u.local_vars | u.free_vars:
            return
        ctor = i.find(u, value, ir.IRCallStmt)
        if not ctor or ctor.stmt_id not in i.sites or ctor.func_var != value.func.id:
            return
        if ctor.pos_args != ((first, False),) or op.pos_args != (
            (model, False),
            (label, False),
            (ctor.target, False),
        ):
            return
        mod = i.mods[u.module_qualname]
        result = self._descriptor(mod, value.func.id)
        if not result:
            return
        cls, getter, path = result
        if "__init__" in cls.local_vars:
            init = w.single(cls, "__init__")
            if (
                not isinstance(init, ir.IRFuncDef)
                or init.decorator_vars
                or not _basis(w, cls, init)
            ):
                return
            f = w.units[init.child_scope_id]
            if not _ordinary(w, f) or not bind(
                Member(f, "method", True), ctor, None, arguments(ctor)
            ):
                return
        elif not any(s.operation == "imported_base" for s in path):
            return
        steps = (
            *path,
            Step(ctor.stmt_id, "descriptor_call", cls.qualname),
            Step(op.stmt_id, "conditional_setattr", u.qualname),
        )
        return (
            cls.qualname,
            getter,
            ctor.stmt_id,
            (var(mod.scope_id, value.func.id), cls.qualname),
            steps,
        )

    def _declaration(self, u, key, node, hooks):
        i, w = self.i, self.w
        if len(node.args) != 1 or node.keywords or not isinstance(node.args[0], ast.Name):
            return
        candidate = i.entry(u, node.args[0], i.classes)
        if not candidate:
            return
        provider, source = candidate
        actor = i.chain.member(provider, "contribute_to_class")
        if not actor or actor.scope.scope_id not in hooks:
            return
        holder = w.units.get(actor.scope.parent_scope_id)
        definition = holder and w.single(holder, "contribute_to_class")
        if (
            not isinstance(definition, ir.IRFuncDef)
            or definition.child_scope_id != actor.scope.scope_id
        ):
            return
        lineage = self._parent(provider, holder.qualname, kind="provider")
        if lineage is None:
            return
        if i.replaced(provider, "contribute_to_class") or i.replaced(u.qualname, key):
            return
        descriptor, getter, install, base, proof = hooks[actor.scope.scope_id]
        ref = i.entry(u, node.func, i.functions)
        if not ref:
            return
        wrapper = w.keys[ref[0]][0]
        if (
            wrapper.scope_id not in i.trees
            or i.trees[wrapper.scope_id].decorator_list
            or not _ordinary(w, wrapper)
        ):
            return
        assigned = i.find(u, node, ir.IRCallStmt)
        if not assigned or assigned.stmt_id not in i.sites or w.single(u, key) is not assigned:
            return
        if assigned.pos_args != ((node.args[0].id, False),) or assigned.target != key:
            return
        bound = bind(
            Member(wrapper, "function", True), assigned, None, arguments(assigned), bound=False
        )
        arg = _first(wrapper)
        if (
            not bound
            or bound[1] != ((node.args[0].id, arg),)
            or w.binding.get((wrapper.scope_id, arg))
        ):
            return
        found = []
        for val, ret in i.returns.get(wrapper.scope_id, ()):
            if (
                not isinstance(val, ast.Call)
                or val.args
                or val.keywords
                or not named(val.func, arg)
            ):
                continue
            alloc = i.find(wrapper, val, ir.IRCallStmt)
            if not alloc or alloc.stmt_id not in i.sites or alloc.target != ret.value_var:
                continue
            if alloc.func_var == arg and alloc.target and w.single(wrapper, alloc.target) is alloc:
                found.append((alloc, ret))
        if len(found) != 1:
            return
        ctor, ret = found[0]
        local = tuple(w.classes[c] for c in i.chain.local_order(provider))
        if not local or any("__new__" in c.local_vars for c in local):
            return
        if any(i.replaced(provider, k) for k in ("__new__", "__init__", "__bases__", "__class__")):
            return
        if any("__init__" in c.local_vars for c in local):
            init = i.chain.member(provider, "__init__")
            if not init or init.binding != "method" or not _ordinary(w, init.scope):
                return
            if not bind(init, ctor, None, arguments(ctor)):
                return
        label = node.args[0].id
        slots = (
            var(u.scope_id, key),
            var(wrapper.scope_id, ctor.target),
            returned(wrapper.scope_id),
        )
        inputs = ((var(w.layout[source][0].scope_id, label), provider), base)
        path = (
            Step(source, "provider_argument", provider),
            *lineage,
            Step(ref[1], "wrapper_reference", wrapper.qualname),
            Step(ctor.stmt_id, "provider_call", provider),
            Step(ret.stmt_id, "provider_return", provider),
            Step(assigned.stmt_id, "provider_field", u.qualname),
            Step(
                definition.stmt_id,
                "conditional_contribution",
                actor.scope.qualname,
            ),
            *proof,
        )
        return Installed(
            u.qualname,
            key,
            provider,
            descriptor,
            getter,
            wrapper,
            ctor.stmt_id,
            assigned.stmt_id,
            install,
            slots,
            inputs,
            path,
        )

    def _parent(self, model, owner, seen=(), *, kind="model"):
        """Keep a concrete local path, without claiming anything about external bases."""
        w, i = self.w, self.i
        if model in seen or len(seen) > 7:
            return
        if model == owner:
            return ()
        if model not in w.definitions or not _unique(w, w.classes[model]):
            return
        mod, st = w.definitions[model]
        ast_cls = w.lens.classes[model]
        if len(st.base_vars) != len(ast_cls.bases):
            return
        for term, raw in zip(ast_cls.bases, st.base_vars, strict=True):
            base = i.entry(mod, term, i.classes)
            if not base or owner not in i.chain.local_order(base[0]):
                continue
            if not i.operand(mod, raw, term):
                continue
            path = self._parent(base[0], owner, (*seen, model), kind=kind)
            if path is not None:
                return (
                    Step(base[1], "base_reference", base[0]),
                    Step(st.stmt_id, "derived_" + kind, model),
                    *path,
                )

    def _extended(self, path, rec):
        w, i = self.w, self.i
        # Keep re-exports and the terminal class or function declarations in the
        # fingerprint and in the current IR check, even for cross-module reads.
        referenced = {s.site for s in path}
        extended = []
        for step in path:
            extended.append(step)
            if step.operation not in (
                "provider_argument",
                "base_reference",
                "wrapper_reference",
                "model_reference",
            ):
                continue
            for via in i.hops.get((step.site, step.symbol), ()):
                if via not in referenced:
                    extended.append(Step(via, "binding_alias", step.symbol))
                    referenced.add(via)
            if step.operation == "wrapper_reference":
                declaration = _ordinary(w, rec.wrapper)
            else:
                origin = w.definitions.get(step.symbol)
                declaration = origin and origin[1]
            if not declaration:
                return
            if declaration.stmt_id not in referenced:
                extended.append(Step(declaration.stmt_id, "binding_target", step.symbol))
                referenced.add(declaration.stmt_id)
        return tuple(extended)

    def _offer(self, u, op, model, site):
        w, i = self.w, self.i
        key = op.attr_name
        if not _unique(w, w.classes[model]):
            return
        if any(i.replaced(model, k) for k in (key, "__bases__", "__class__")):
            return
        owner = next(
            (x for x in i.chain.local_order(model) if key in w.index.writes.get(x, ())), None
        )
        rec = self.installed.get((owner, key))
        if not rec:
            return
        bases = self._parent(model, owner)
        if bases is None:
            return
        binding = w.layout[site][0]
        model_input = (var(binding.scope_id, op.base_var), model)
        path = (
            Step(site, "model_reference", model),
            *bases,
            *rec.path,
            Step(op.stmt_id, "conditional_class_read", model),
        )
        target = rec.getter
        extended = self._extended(path, rec)
        if not extended:
            return
        path = tuple(extended)
        if target is u or len(path) > Table.depth:
            return
        stable = []
        for step in path:
            pair = w.layout.get(step.site)
            if not pair or not _basis(w, *pair):
                return
            scope, stmt = pair
            file = self.catalog._file(scope)
            if not file:
                return
            stable.append(
                (
                    norm(scope.qualname),
                    file,
                    _span(stmt),
                    type(stmt).__name__,
                    step.operation,
                    norm(step.symbol),
                )
            )
        labels = (
            norm(u.qualname),
            _span(op),
            norm(model),
            norm(owner),
            key,
            norm(rec.provider),
            norm(target.qualname),
        )
        fingerprint = sha256(
            json.dumps((labels, stable), separators=(",", ":")).encode()
        ).hexdigest()
        e = Event(
            op.stmt_id,
            u.scope_id,
            target.scope_id,
            "contributed_descriptor",
            Receiver(rec.descriptor, None),
            Origin(None, None, None, path),
        )
        return Offer(Address(*labels, fingerprint), e, rec, (model_input, *rec.class_inputs))

    def offers(self):
        i = self.i
        if not self.installed:
            return
        fields = {field for _, field in self.installed}
        for u in i.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION:
                continue
            if not any(isinstance(s, ir.IRLoadAttr) and s.attr_name in fields for s in u.stmts):
                continue
            for term in _contents(i.trees[u.scope_id]):
                if (
                    not isinstance(term, ast.Attribute)
                    or term.attr not in fields
                    or not isinstance(term.ctx, ast.Load)
                ):
                    continue
                if not isinstance(term.value, ast.Name) or not i.valid(u, term):
                    continue
                model = i.entry(u, term.value, i.classes)
                if not model:
                    continue
                op = i.find(u, term, ir.IRLoadAttr)
                if not op or op.base_var != term.value.id or op.attr_name != term.attr:
                    continue
                self.count["class_reads"] += 1
                if row := self._offer(u, op, *model):
                    yield row


def _possible(w):
    return any(u.qualname.endswith(".contribute_to_class") for u in w.units.values())


def catalog(world):
    return tuple(sorted({p.address for p in Inventory(world).offers()})) if _possible(world) else ()


def _positive(ctx, place, expected):
    _, owner, label = place
    slot = ctx.slots._slot_map.get(ids.make_var_slot_desc(owner, label))
    value = ctx.s._vals.get(slot) if slot is not None else None
    if not value or value.v_heur:
        return False
    for token in value.v_exact:
        atom = ctx.slots.get_atom(token)
        if atom.kind is ids.AtomKind.CLASS and atom.qualname == expected:
            return True
    return False


def _check(engine, row, positive):
    rec = row.install
    e = row.event
    w, ev = engine.world, engine.ev
    target = w.units[e.target].qualname
    if (
        e.site in ev.closed
        or (e.site, target) in ev.exact
        or (e.site, e.target) in engine.table.events
    ):
        return "duplicate_or_closed"
    for s in e.proof.path:
        pair = w.layout.get(s.site)
        if not pair or not _basis(w, *pair) or pair[0].module_qualname in ev.polluted:
            return "stale"
    if any(place in ev.blocked or not positive(place, cls) for place, cls in row.inputs):
        return "class_unavailable"
    if any(
        pair not in ev.exact
        for pair in (
            (rec.install, rec.descriptor),
            (rec.constructor, rec.provider),
            (rec.assignment, rec.wrapper.qualname),
        )
    ):
        return "missing_call"
    token = ev.allocations.get((rec.constructor, rec.provider))
    if token is None:
        return "missing_allocation"
    for place in rec.token_slots:
        if place in ev.blocked or not any(
            (t, c, p) == (token, rec.provider, rec.constructor)
            for _, t, c, p in ev.anchors.get(place, ())
        ):
            return "unsupported_field"
    return "admitted"


def release(engine, directions=None):
    """Add conditional receipts only after the normal search and all transfers."""
    w, t = engine.world, engine.table
    count = Counter()
    if not w.ctx or t.stop or not _possible(w):
        return count
    plan = w.ctx.s._plan
    if not plan or not (
        plan.stage_one
        and plan.positive_events
        and plan.conditional_events
        and plan.contributed_descriptors
    ):
        return count
    if directions is not None:
        if type(directions) not in (list, tuple) or not 0 < len(directions) <= 1024:
            return count
        if any(
            type(d) is not Address
            or type(d.span) is not tuple
            or len(d.span) != 4
            or any(type(x) is not int for x in d.span)
            or any(
                type(x) is not str
                for x in (d.scope, d.model, d.owner, d.field, d.provider, d.target, d.digest)
            )
            for d in directions
        ):
            return count
        directions = frozenset(directions)
    started = process_time_ns()
    solver = w.ctx.s
    revision = solver.settled_publication()
    if revision is None or solver._budget_exhausted:
        return count
    # A stable solver may already have advanced before a caller reuses this search.
    guard = engine.transfers.auth
    if (
        guard.ctx is not w.ctx
        or guard.revision is not revision
        or guard.ev is not engine.ev
        or engine.ev is not t.ev
        or t.world is not w
    ):
        count["cancelled"] += 1
        return count
    pending = {}
    proposals = Inventory(w)
    for row in proposals.offers():
        if directions is not None and row.address not in directions:
            continue
        status = _check(engine, row, lambda place, q: _positive(w.ctx, place, q))
        count[status] += 1
        if status == "admitted":
            e = row.event
            pending[e.site, e.target] = e
    if t.stop or not guard.current() or solver.settled_publication() is not revision:
        count["cancelled"] += 1
        return count
    for key, e in pending.items():
        if key not in t.events:
            t.events[key] = e
            count["added"] += 1
    count.update(proposals.count)
    count["cpu_ns"] = process_time_ns() - started
    t.count.update({"contribution_" + k: v for k, v in count.items()})
    return count
