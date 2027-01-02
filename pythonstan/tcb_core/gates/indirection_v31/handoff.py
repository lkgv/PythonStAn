"""Follow a called formal backwards through real, bound invocations.

A nominal receiver is a condition of a route. No class token gets created.
Local function hops need their own physical definition. A member hop
requires a real method read, direction, call and a successful full bind.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from hashlib import sha256

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.indirection_v31.variadic_use import _body, _valid
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import Member


def _formal(w, u, name):
    sig = u.param_sig
    return bool(
        sig
        and name in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
        and not w.binding.get((u.scope_id, name))
        and name not in u.cell_vars
    )


def _one(rows, reason):
    require(len(rows) == 1, reason)
    return rows[0]


def _plain(u, node):
    return (
        u.kind == ir.ScopeKind.FUNCTION
        and u.param_sig
        and isinstance(node, ast.FunctionDef)
        and not node.decorator_list
        and not u.is_comprehension
    )


def _named(expr, value, op):
    items = [x for x, (v, _) in zip(expr.args, op.pos_args, strict=True) if v == value]
    items.extend(x.value for x, (_, v) in zip(expr.keywords, op.kw_args, strict=True) if v == value)
    return _one(items, "argument")


def _before(w, u, name, prior):
    st = w.single(u, name)
    require(
        st and st.stmt_id not in u.compiler_only_dispatch_ids and precedes(u, st, prior), "flow"
    )
    return st


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.bodies = Bodies(w, None, family._public)
        self.chain = family.Lineage(w, lambda q: symbol(norm(q)))
        self.by_name = defaultdict(list)
        self.members = defaultdict(list)
        self.syntax = defaultdict(list)
        self.declared = defaultdict(list)
        self.digest = {}
        self.kinds = defaultdict(list)
        self.calls = []
        self._index()

    def _index(self):
        w = self.w
        for mod, tree in w.lens.modules.items():
            for n in ast.walk(tree):
                if isinstance(n, ast.Call):
                    self.syntax[mod, _span(n)].append(n)
        for cls in sorted(w.classes):
            if cls not in w.lens.classes:
                continue
            for top in self.chain.local_order(cls):
                self.kinds[top].append(cls)
        self._calls()

    def _calls(self):
        w = self.w
        for u, op in w.layout.values():
            if op.stmt_id in u.compiler_only_dispatch_ids:
                continue
            if isinstance(op, ir.IRFuncDef):
                self.declared[op.child_scope_id].append(op)
            if not isinstance(op, ir.IRCallStmt) or u.kind != ir.ScopeKind.FUNCTION:
                continue
            if arguments(op) is None or op.generator_body is not None:
                continue
            self.calls.append((u, op))
            read = w.single(u, op.func_var)
            if isinstance(read, ir.IRLoadAttr):
                self.members[read.attr_name].append((u, op, read))
            elif op.func_var.isidentifier():
                self.by_name[op.func_var].append((u, op, None))
        self.stats["indexed_calls"] = len(self.calls)

    def declare(self, u):
        node = self.bodies.get(u)
        require(_plain(u, node), "body")
        d = _one(self.declared[u.scope_id], "declaration")
        require(_span(node) == _span(d) and not d.decorator_vars, "definition")
        require(not d.is_generator and not d.is_async, "deferred")
        if u.scope_id not in self.digest:
            self.digest[u.scope_id] = sha256(ast.dump(node).encode()).hexdigest()
        return (
            Step("declaration", d.stmt_id, u.qualname),
            Step("source-sha256", d.stmt_id, self.digest[u.scope_id]),
        )

    def call(self, u, op):
        e = _one(self.syntax[u.module_qualname, _span(op)], "expression")
        require(len(e.args) == len(op.pos_args) and len(e.keywords) == len(op.kw_args), "args")
        require(tuple(x.arg for x in e.keywords) == tuple(k for k, _ in op.kw_args), "keys")
        require(not any(isinstance(x, ast.Starred) for x in e.args), "unpack")
        require(not any(x.arg is None for x in e.keywords), "keywords")
        return e

    def root(self, u, read):
        # Permit a concrete field path even across a captured free variable.
        # No bare class-name guess starts a receiver chain.
        name = read.base_var
        terms = []
        before = read
        w = self.w
        for _ in range(5):
            if name in u.free_vars:
                outer = self.bodies.source_owner(u, name)
                require(outer and u.parent_scope_id == outer.scope_id, "capture")
                before = _one(self.declared[u.scope_id], "lexical")
                terms.append(Step("cell", before.stmt_id, name))
                u = outer
            if _formal(w, u, name):
                p = w.units.get(u.parent_scope_id)
                home = (
                    p.qualname
                    if p and p.kind == ir.ScopeKind.CLASS and family._first(u) == name and not terms
                    else None
                )
                terms.append(Step("formal", before.stmt_id, name))
                return home, tuple(reversed(terms))
            link = _before(w, u, name, before)
            require(isinstance(link, ir.IRLoadAttr), "field")
            terms.append(Step("field-bridge", link.stmt_id, link.attr_name))
            name = link.base_var
            before = link
        raise Refused("depth")

    def binder(self, fn, st, receiver):
        self.stats["native_binds"] += 1
        args = bind(
            Member(fn, "method" if receiver else "function", False),
            st,
            None,
            arguments(st),
            bound=receiver,
        )
        require(args and (not receiver or args[0]), "rejected_arity")
        return args[1]

    def entry(self, host, op, read, fn, role):
        w = self.w
        expr = self.call(host, op)
        steps = self.declare(host) + self.declare(fn)
        name = fn.qualname.rpartition(".")[2]
        if read:
            owner = w.units[fn.parent_scope_id]
            require(owner.kind == ir.ScopeKind.CLASS and owner.qualname in w.classes, "owner")
            require(
                isinstance(expr.func, ast.Attribute)
                and expr.func.attr == name
                and _span(read) == _span(expr.func)
                and precedes(host, read, op),
                "use",
            )
            direct = self.chain.member(owner.qualname, name)
            require(direct and direct.scope is fn and direct.binding == "method", "resolve")
            home, path = self.root(host, read)
            if home:
                require(owner.qualname in self.chain.local_order(home), "unrelated")
                m = self.chain.member(home, name)
                require(m and m.scope is fn, "overridden")
            steps += (*path, Step("receiver", read.stmt_id, home or owner.qualname))
        else:
            require(isinstance(expr.func, ast.Name) and expr.func.id == name, "name")
            require(host.scope_id == fn.parent_scope_id, "not-local")
            definition = _before(w, host, name, op)
            require(
                isinstance(definition, ir.IRFuncDef) and definition.child_scope_id == fn.scope_id,
                "shadowed",
            )
        route = self.binder(fn, op, read is not None)
        value = _one([arg for arg, param in route if param == role], "route")
        steps += (Step("transfer", op.stmt_id, role), Step("bind", op.stmt_id, fn.qualname))
        return value, _named(expr, value, op), steps

    def origins(self, fn, role, trail=(), fuel=None):
        if fuel is None:
            fuel = [128]
        if len(trail) >= 3:
            return
        owner = self.w.units[fn.parent_scope_id]
        name = fn.qualname.rpartition(".")[2]
        bank = self.members if owner.kind == ir.ScopeKind.CLASS else self.by_name
        sources = bank.get(name, ())
        if len(sources) > 96:
            self.stats["width_limit"] += 1
            return
        for host, op, read in sources:
            if op.stmt_id in trail:
                continue
            if not fuel[0]:
                self.stats["context_limit"] += 1
                return
            fuel[0] -= 1
            self.stats["entry_checks"] += 1
            try:
                raw, expr, path = self.entry(host, op, read, fn, role)
                if _formal(self.w, host, raw):
                    for u, load, seq in self.origins(host, raw, (*trail, op.stmt_id), fuel):
                        yield u, load, seq + path
                elif isinstance(expr, ast.Attribute):
                    load = _before(self.w, host, raw, op)
                    require(
                        isinstance(load, ir.IRLoadAttr)
                        and load.attr_name == expr.attr
                        and _span(load) == _span(expr),
                        "operand",
                    )
                    yield host, load, path
            except Refused as e:
                self.stats["blocked_" + str(e)] += 1

    def candidates(self, u, call, owner, read, steps):
        w = self.w
        method = read.attr_name
        home = w.units.get(owner.parent_scope_id)
        require(home and home.kind == ir.ScopeKind.CLASS and home.qualname in w.classes, "class")
        require(
            read.base_var == family._first(owner) and _formal(w, owner, read.base_var),
            "receiver-formal",
        )
        require(not method.startswith("__"), "special")
        for cls in self.kinds[home.qualname]:
            m = self.chain.member(cls, method)
            if not m or m.binding != "method" or not _valid(w, m.scope):
                continue
            try:
                _body(w, m)
                proof = self.declare(m.scope)
                self.binder(m.scope, call, True)
                start = Step("capture-member", read.stmt_id, cls)
                path = (*proof, start, *steps, Step("bind", call.stmt_id, m.scope.qualname))
                yield Candidate(
                    u.qualname,
                    m.scope.qualname,
                    _span(call),
                    call.stmt_id,
                    "handoff.formal",
                    "conditional",
                    path,
                    ("nominal-receiver", "host-entry", "callback-delivery", "control-flow"),
                )
            except Refused as exc:
                self.stats["blocked_" + str(exc)] += 1

    def scan(self, focus=None):
        valid = {}
        for u, call in self.calls:
            if focus is not None and call.stmt_id not in focus:
                continue
            if not _formal(self.w, u, call.func_var):
                continue
            self.stats["searched"] += 1
            try:
                expr = self.call(u, call)
                require(isinstance(expr.func, ast.Name) and expr.func.id == call.func_var, "invoke")
                for owner, load, steps in self.origins(u, call.func_var):
                    try:
                        for r in self.candidates(u, call, owner, load, steps):
                            valid[tuple(r.path)] = r
                    except Refused as e:
                        self.stats["blocked_" + str(e)] += 1
            except Refused as e:
                self.stats["blocked_" + str(e)] += 1
        return tuple(valid.values())


def guard(engine, row):
    w = engine.world
    ev = engine.ev
    for step in row.path:
        owner, op = w.layout[step.site]
        require(owner.module_qualname not in ev.polluted, "polluted-bridge")
        if step.operation == "field-bridge":
            require(var(owner.scope_id, op.target) not in ev.known, "closed-carrier")
        elif step.operation in ("receiver", "capture-member"):
            name = var(owner.scope_id, op.base_var)
            if name in ev.known:
                require(
                    any(cls == step.symbol for _, _, cls, _ in ev.anchors.get(name, ())),
                    "disjoint-closed",
                )
            if step.operation == "capture-member":
                require(var(owner.scope_id, op.target) not in ev.known, "closed-callback")
        elif step.operation == "bind" and step.site != row.statement:
            require(
                step.site not in ev.closed or (step.site, step.symbol) in ev.exact, "closed-bridge"
            )
        elif step.operation == "transfer":
            name = next(s.symbol for s in row.path if s.site == step.site and s.operation == "bind")
            unit = _one(w.keys[name], "callee")
            require(var(unit.scope_id, step.symbol) not in ev.known, "closed-role")
