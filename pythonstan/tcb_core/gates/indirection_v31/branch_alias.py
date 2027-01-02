"""Conditional invocations of functions selected by module bindings.
Every path has an explicit source, binding writes and a terminal native call.
Module choice, guards and host entry remain hypotheses. Produces no values.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_family_v31 import _public
from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies
from pythonstan.tcb_core.gates.witness_routes_v31 import reason, signed_target
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import Member

LIMIT = 8
WIDTH = 8
TRIALS = 96


@dataclass(frozen=True, slots=True)
class Binding:
    stmt: object
    source: object
    gates: tuple
    name: str


def _one(values, why):
    values = tuple(values)
    require(len(values) == 1, why)
    return values[0]


def _parts(expr):
    if isinstance(expr, ast.Name):
        return (expr.id,)
    if isinstance(expr, ast.Attribute):
        head = _parts(expr.value)
        if head:
            return (*head, expr.attr)
    return ()


def _sat(terms, extra):
    choices = dict(terms)
    for test, value in extra:
        if test in choices and choices[test] != value:
            return None
        choices[test] = value
    return tuple(sorted(choices.items()))


def _survive(terms, blocked):
    # A later write must be infeasible on the selected branch. Enumerate
    # the first guard on which it differs, refusing exponential tails.
    if _sat(terms, blocked) is None:
        yield terms
        return
    for key, value in blocked:
        other = _sat(terms, ((key, not value),))
        if other is not None:
            yield other
        terms = _sat(terms, ((key, value),))


def _live(rows, i, terms):
    base = _sat(terms, rows[i].gates)
    option = {base} if base is not None else set()
    for later in rows[i + 1 :]:
        option = {z for x in option for z in _survive(x, later.gates)}
        require(len(option) <= WIDTH, "branch-limit")
    return sorted(option)


class Scanner:
    def __init__(self, w):
        self.w = w
        self.bodies = Bodies(w, None, _public)
        self.stats = Counter()
        self.pos = {}
        self.exports = defaultdict(list)
        self.blocked = defaultdict(set)
        self.modules = {}
        self.package_names = defaultdict(list)
        self.modules_hash = {}
        self.requests = {}
        self.topcalls = set()
        for u in w.units.values():
            if u.kind is ir.ScopeKind.MODULE:
                self.modules[u.module_qualname] = u
                self.package_names[norm(u.module_qualname)].append(u)
            for p, st in enumerate(u.stmts):
                self.pos[st.stmt_id] = p
        for u in self.modules.values():
            if u.module_qualname in self.w.lens.modules:
                self._collect(u, self.w.lens.modules[u.module_qualname])
        for u in w.units.values():
            if u.kind is ir.ScopeKind.FUNCTION:
                for st in u.stmts:
                    if isinstance(st, ir.IRStoreAttr):
                        self._conflict(u, st.base_var, st.attr_name)

    def _namespace(self, u, tree):
        for n in ast.walk(tree):
            if isinstance(n, ast.Global):
                self.blocked[u.scope_id].update(n.names)
            if isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
                self.blocked[u.scope_id].add("*")
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Del):
                self.blocked[u.scope_id].add(n.id)
            if (
                isinstance(n, ast.Attribute)
                and isinstance(n.ctx, (ast.Store, ast.Del))
                and isinstance(n.value, ast.Name)
            ):
                self._conflict(u, n.value.id, n.attr)
            if (
                (
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name)
                    and n.func.id in ("setattr", "delattr")
                )
                and len(n.args) >= 2
                and isinstance(n.args[0], ast.Name)
            ):
                key = n.args[1]
                self._conflict(
                    u,
                    n.args[0].id,
                    key.value
                    if isinstance(key, ast.Constant) and isinstance(key.value, str)
                    else "*",
                )
            if (
                (
                    isinstance(n, ast.Subscript)
                    and isinstance(n.ctx, (ast.Store, ast.Del))
                    and isinstance(n.value, ast.Call)
                )
                and isinstance(n.value.func, ast.Name)
                and n.value.func.id == "globals"
            ):
                self.blocked[u.scope_id].add(
                    n.slice.value
                    if isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str)
                    else "*"
                )

    def _collect(self, u, tree):
        tags = defaultdict(list)
        for st in u.stmts:
            if st.stmt_id not in u.compiler_only_dispatch_ids:
                tags[_span(st)].append(st)
        self._namespace(u, tree)
        self._suite(u, tree.body, tags, ())
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.Expr)):
                self.topcalls.update(n for n in ast.walk(node) if isinstance(n, ast.Call))
        # A direct attribute update must not become an invisible shadow of
        # an imported module. Other forms of reflection remain a state gap.

    def _conflict(self, u, base, name):
        for op in self.w.binding.get((u.scope_id, base), ()):
            if not isinstance(op, ir.IRImportStmt):
                continue
            module = resolve_relative_qualname(
                u.module_qualname,
                u.module_qualname in self.w.lens.packages,
                op.module_qualname,
                op.relative_level,
            )
            if not module:
                continue
            if op.imported_symbol:
                module += "." + op.imported_symbol
            for home in self.package_names.get(norm(module), ()):
                self.blocked[home.scope_id].add(name)

    def _branches(self, u, n, tags, gates):
        if isinstance(n.test, ast.Constant):
            branch = n.body if bool(n.test.value) else n.orelse
            self._suite(u, branch, tags, gates)
        else:
            tag = (norm(u.qualname), _span(n.test))
            self._suite(u, n.body, tags, (*gates, (tag, True)))
            self._suite(u, n.orelse, tags, (*gates, (tag, False)))

    def _assigned_name(self, u, n, tags, gates):
        targets = n.targets if isinstance(n, ast.Assign) else [n.target]
        if len(targets) != 1 or not isinstance(targets[0], ast.Name) or n.value is None:
            return
        name = targets[0].id
        for st in tags[_span(n.value)]:
            if st in self.w.binding.get((u.scope_id, name), ()):
                self._mark(u, name, st, n.value, gates)

    def _suite(self, u, nodes, tags, gates):
        for n in nodes:
            if isinstance(n, ast.If):
                self._branches(u, n, tags, gates)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for st in tags[_span(n)]:
                    if isinstance(st, (ir.IRFuncDef, ir.IRClassDef)) and st.target_var == n.name:
                        self._mark(u, n.name, st, n, gates)
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for st in tags[_span(n)]:
                    if isinstance(st, ir.IRImportStmt):
                        self._mark(u, st.target_var, st, n, gates)
            elif isinstance(n, (ast.Assign, ast.AnnAssign)):
                self._assigned_name(u, n, tags, gates)

    def _mark(self, u, name, st, source, gates):
        self.exports[u.scope_id, name].append(Binding(st, source, gates, name))

    def _module(self, name):
        return _one(self.package_names.get(norm(name), ()), "module")

    def _scope(self, u):
        return (
            u.module_qualname not in self.w.tainted
            and len(self.w.keys[u.qualname]) == 1
            and u.qualname not in self.w.lens.ambiguous
        )

    def _rows(self, u, name, before):
        require(
            self._scope(u) and not self.blocked[u.scope_id].intersection({name, "*"}), "unstable"
        )
        key = u.scope_id, name
        rows = self.exports.get(key, ())
        require(rows, "definition")
        require(len(rows) <= WIDTH, "writer-limit")
        require(
            {r.stmt.stmt_id for r in rows} == {s.stmt_id for s in self.w.binding.get(key, ())},
            "writer",
        )
        return sorted(
            (r for r in rows if before is None or self.pos[r.stmt.stmt_id] < before),
            key=lambda x: self.pos[x.stmt.stmt_id],
        )

    def _step(self, op, st, key):
        return Step(op, st.stmt_id, key)

    def _definition(self, u, decl):
        n, op = decl.source, decl.stmt
        require(
            isinstance(n, ast.FunctionDef)
            and not op.is_async
            and not op.is_generator
            and not op.decorator_vars,
            "decorator",
        )
        fn = self.w.units.get(op.child_scope_id)
        require(
            fn and self._scope(fn) and fn.parent_scope_id == u.scope_id and fn.param_sig, "function"
        )
        stamp = self.w.lens.defs.get(fn.qualname)
        require(
            getattr(stamp, "node", None) is n
            or (stamp is None and decl.gates and fn.qualname == u.module_qualname + "." + n.name),
            "declaration",
        )
        return fn

    def _from(self, u, record, tail, terms, seen):
        op = record.stmt
        module = resolve_relative_qualname(
            u.module_qualname,
            u.module_qualname in self.w.lens.packages,
            op.module_qualname,
            op.relative_level,
        )
        require(module, "relative-import")
        if op.imported_symbol:
            require(op.imported_symbol != "*", "star")
            child = (module + "." + op.imported_symbol).strip(".")
            if tail and norm(child) in self.package_names:
                for package in self.package_names.get(norm(module), ()):
                    require(
                        not self.w.binding.get((package.scope_id, op.imported_symbol)),
                        "module-shadow",
                    )
                home = self._module(child)
                chain = tail
            else:
                home = self._module(module)
                chain = (op.imported_symbol, *tail)
        else:
            linked = tuple(module.split("."))
            if len(linked) > 1 and op.target_var == linked[0]:
                require(tail[: len(linked) - 1] == linked[1:], "package")
                tail = tail[len(linked) - 1 :]
            home = self._module(module)
            chain = tail
        require(chain, "not-function")
        tag = self._step("import", op, home.module_qualname + "." + chain[0])
        for fn, path, guards in self._resolve(home, chain, None, terms, seen):
            yield fn, (*path, tag), guards

    def _resolve(self, u, parts, before, terms, seen):
        name, *others = parts
        tail = tuple(others)
        key = u.scope_id, name
        require(key not in seen and len(seen) < LIMIT, "depth")
        rows = self._rows(u, name, before)
        for index, record in enumerate(rows):
            for gates in _live(rows, index, terms):
                if self.fuel <= 0:
                    self.stats["enumeration_limit"] += 1
                    return
                self.fuel -= 1
                try:
                    yield from self._value(u, record, tail, gates, (*seen, key))
                except Refused as e:
                    self.stats["skip_" + str(e)] += 1

    def _value(self, u, record, tail, gates, seen):
        st = record.stmt
        if isinstance(st, ir.IRFuncDef):
            require(not tail, "attribute")
            target = self._definition(u, record)
            yield target, (self._step("function", st, target.qualname),), gates
            return
        if isinstance(st, ir.IRImportStmt):
            yield from self._from(u, record, tail, gates, seen)
            return
        parts = _parts(record.source)
        if isinstance(st, ir.IRCopyVar):
            require(not st.may_read_unbound and parts == (st.source,), "copy")
        elif isinstance(st, ir.IRLoadAttr):
            require(parts == (st.base_var, st.attr_name), "attribute")
        else:
            raise Refused("not-copy")
        before = self.pos[st.stmt_id]
        tag = self._step("alias-write", st, u.module_qualname + "." + record.name)
        for fn, path, terms in self._resolve(u, (*parts, *tail), before, gates, seen):
            yield fn, (*path, tag), terms

    def _enclosing(self, u):
        # Bodies matches every named nested definition to its parent statement,
        # source span and one original scope. No activation is inferred here.
        path = []
        while u.scope_id in self.bodies.entries:
            entry = self.bodies.entries[u.scope_id]
            require(isinstance(entry, ir.IRFuncDef) and not entry.decorator_vars, "closure")
            path.append(self._step("lexical-function", entry, u.qualname))
            u = self.w.units[u.parent_scope_id]
        return tuple(reversed(path))

    def _local(self, u, name, position):
        st = self.w.single(u, name)
        require(isinstance(st, ir.IRImportStmt) and self.pos[st.stmt_id] < position, "local")
        body = self.bodies.get(u)
        require(
            body
            and any(
                isinstance(n, (ast.Import, ast.ImportFrom)) and _span(n) == _span(st)
                for n in body.body
            ),
            "import-scope",
        )
        require(
            not any(
                (isinstance(n, ast.Name) and n.id in ("setattr", "delattr"))
                or (isinstance(n, ast.Nonlocal) and name in n.names)
                or (isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Del))
                for n in ast.walk(body)
            ),
            "local-mutation",
        )
        return Binding(st, None, (), name)

    def _head(self, u, call, expr):
        parts = _parts(expr.func)
        require(parts and len(parts) <= 4, "computed")
        current = call.func_var
        position = self.pos[call.stmt_id]
        at = expr.func
        reads = ()
        for part in reversed(parts[1:]):
            st = self.w.single(u, current)
            require(
                isinstance(st, ir.IRLoadAttr)
                and st.attr_name == part
                and _span(st) == _span(at)
                and self.pos[st.stmt_id] < position,
                "access",
            )
            reads = (self._step("module-read", st, part), *reads)
            current, position, at = st.base_var, self.pos[st.stmt_id], at.value
        require(current == parts[0], "head")
        home = self.modules.get(u.module_qualname)
        require(home and self._scope(u), "host")
        if u is home:
            require(expr in self.topcalls, "module-flow")
            stream = self._resolve(u, parts, position, (), ())
        elif current in u.global_vars and current not in u.local_vars | u.free_vars | u.cell_vars:
            stream = self._resolve(home, parts, None, (), ())
        elif current in u.free_vars:
            owner = self.bodies.source_owner(u, current)
            require(owner and owner is not u and self._scope(owner), "free-cell")
            before = _one(
                (p for p in self._enclosing(u) if self.w.layout[p.site][0] is owner), "free-parent"
            )
            source = self._local(owner, current, self.pos[before.site])
            stream = self._from(owner, source, parts[1:], (), ())
            reads = (self._step("free-import", call, current), *reads)
        else:
            source = self._local(u, current, position)
            stream = self._from(u, source, parts[1:], (), ())
        lexical = self._enclosing(u)
        for target, path, terms in stream:
            yield target, (*path, *lexical, *reads), terms

    def _kind(self, path, gates):
        aliases = sum(z.operation == "alias-write" for z in path)
        imports = sum(z.operation == "import" for z in path)
        if gates:
            return "branch"
        if aliases:
            return "copy"
        if imports >= 2:
            return "export"
        return None

    def _proof(self, u, call, target, path, gates):
        modules = {self.w.layout[step.site][0].module_qualname for step in path}
        modules.update({u.module_qualname, target.module_qualname})
        for name in modules:
            if name not in self.modules_hash:
                tree = self.w.lens.modules[name]
                self.modules_hash[name] = sha256(
                    ast.dump(tree, include_attributes=True).encode()
                ).hexdigest()
        stamp = tuple(sorted((norm(m), self.modules_hash[m]) for m in modules))
        signature = sha256(repr((stamp, gates)).encode()).hexdigest()
        if gates:
            label = " & ".join(
                f"{name}@{loc[0]}.{loc[1]}={int(value)}" for (name, loc), value in gates
            )
            path = (*path, self._step("branch-selection", call, label))
        return (
            *path,
            self._step("selection-sha256", call, signature),
            self._step("bind", call, target.qualname),
        )

    def _emit(self, u, call, target, path, gates):
        kind = self._kind(path, gates)
        if not kind:
            return
        self.stats["considered"] += 1
        args = arguments(call)
        require(args is not None, "unpack")
        self.stats["native_binds"] += 1
        plan = bind(Member(target, "function", False), call, None, args, bound=False)
        if not plan:
            self.stats["failed_binds"] += 1
            raise Refused("arity")
        steps = self._proof(u, call, target, path, gates)
        gaps = ("caller-entry", "module-state", "import-phase") + (
            ("branch-selection",) if gates else ()
        )
        if any(p.operation == "lexical-function" for p in path):
            gaps = (*gaps, "closure-instance")
        row = Candidate(
            u.qualname,
            target.qualname,
            _span(call),
            call.stmt_id,
            "branchalias." + kind,
            "conditional",
            steps,
            gaps,
        )
        denial = reason(self.w, row)
        require(not denial and signed_target(row), denial or "target")
        rank = (len(gaps), len(path), steps[-2].symbol)
        key = (call.stmt_id, target.qualname)
        if key not in self.requests or rank < self.requests[key][0]:
            self.requests[key] = (rank, row)

    def _attempt(self, u, call, term):
        self.fuel = TRIALS
        self.stats["calls"] += 1
        try:
            for fn, path, gates in self._head(u, call, term):
                try:
                    self._emit(u, call, fn, path, gates)
                except Refused as exc:
                    self.stats["skip_" + str(exc)] += 1
        except Refused as exc:
            self.stats["skip_" + str(exc)] += 1

    def scan(self, focus=None):
        for u in self.w.units.values():
            if u.kind not in (ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE):
                continue
            if u.kind is ir.ScopeKind.MODULE:
                body = self.w.lens.modules.get(u.module_qualname)
            else:
                body = self.bodies.get(u)
            if not isinstance(body, (ast.FunctionDef, ast.Module)):
                continue
            expressions = defaultdict(list)
            for n in members(body):
                if isinstance(n, ast.Call) and _parts(n.func):
                    expressions[_span(n)].append(n)
            for call in u.stmts:
                if (
                    not isinstance(call, ir.IRCallStmt)
                    or call.stmt_id in u.compiler_only_dispatch_ids
                ):
                    continue
                if focus is not None and call.stmt_id not in focus:
                    continue
                terms = expressions.get(_span(call), ())
                if len(terms) != 1:
                    continue
                self._attempt(u, call, terms[0])
        self.stats["rows"] = len(self.requests)
        return tuple(
            self.requests[k][1] for k in sorted(self.requests) if focus is None or k[0] in focus
        )


def guard(engine, row):
    """Apply evidence vetoes to every selected transfer and its source modules."""
    closed = set()
    for step in row.path:
        u, op = engine.world.layout[step.site]
        require(u.module_qualname not in engine.ev.polluted, "polluted")
        if step.operation == "free-import":
            names = (step.symbol,)
        elif step.operation == "import":
            names = (op.target_var,)
        elif step.operation in ("alias-write", "module-read"):
            names = (op.target, op.base_var) if isinstance(op, ir.IRLoadAttr) else (op.target,)
        else:
            names = ()
        for name in names:
            if var(u.scope_id, name) in engine.ev.known:
                closed.add((step.site, name))
    if closed or (engine.world.ctx is not None and row.family == "branchalias.branch"):
        from pythonstan.tcb_core.gates.indirection_v31 import branch_positive

        require(branch_positive.confirm(engine, row, closed), "closed_carrier")
