"""Conditional direct invocations drawn from signed module-level literal sequences.

The evidence consumes original statement identities and the ordinary argument binder.
It never asserts current execution, equality of a placeholder with a list allocation,
list or class stability, an instance/return atom, or a negative finding.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_routes_v31 import reason, signed_target
from pythonstan.tcb_core.gates.witness_world_v31 import Member

MAX_ITEMS = 48
MAX_CHAIN = 12


def one(rows, rule):
    items = list(rows)
    require(len(items) == 1, rule)
    return items[0]


def hop(op, st, label):
    return Step(op, st.stmt_id, label)


def direct(n):
    return n.id if isinstance(n, ast.Name) else None


def body(node):
    """Exclude nested scopes, unconditional exits and statically false arms."""

    def walk(n):
        if isinstance(
            n,
            (
                ast.ClassDef,
                ast.FunctionDef,
                ast.AsyncFunctionDef,
                ast.Lambda,
                ast.GeneratorExp,
                ast.ListComp,
                ast.DictComp,
                ast.SetComp,
            ),
        ):
            return
        if isinstance(n, (ast.If, ast.While)) and isinstance(n.test, ast.Constant):
            yield from block(n.body if n.test.value else n.orelse)
            return
        yield n
        for _, part in ast.iter_fields(n):
            if isinstance(part, list):
                yield from block(part)
            elif isinstance(part, ast.AST):
                yield from walk(part)

    def block(nodes):
        for n in nodes:
            if not isinstance(n, ast.AST):
                continue
            yield from walk(n)
            if isinstance(n, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                break

    yield from block(node.body)


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.modules = {u.qualname: u for u in w.units.values() if u.kind is ir.ScopeKind.MODULE}
        self.defs = {}
        self.declared = defaultdict(list)
        self.parents: dict[ast.AST, ast.AST] = {}
        self.blocked = set()
        self.global_writes = set()
        self.cache = {}
        self._index_source(w)
        for m in self.modules.values():
            for op in m.stmts:
                if isinstance(op, (ir.IRClassDef, ir.IRFuncDef)):
                    self.defs[op.child_scope_id] = op

    def _index_source(self, w):
        for mod, tree in w.lens.modules.items():
            for item in tree.body:
                if isinstance(item, (ast.ClassDef, ast.FunctionDef)):
                    self.declared[mod, item.name].append(item)
                elif (
                    isinstance(item, ast.Assign)
                    and len(item.targets) == 1
                    and direct(item.targets[0])
                ):
                    self.declared[mod, direct(item.targets[0])].append(item)
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom) and any(x.name == "*" for x in n.names):
                    self.blocked.add(mod)
                if isinstance(n, ast.Global):
                    self.global_writes.update((mod, key) for key in n.names)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Del):
                    self.global_writes.add((mod, n.id))
                if isinstance(
                    n,
                    (
                        ast.Assign,
                        ast.NamedExpr,
                        ast.AugAssign,
                        ast.AnnAssign,
                        ast.Delete,
                        ast.Attribute,
                        ast.Subscript,
                        ast.Call,
                        ast.For,
                    ),
                ):
                    for child in ast.iter_child_nodes(n):
                        self.parents[child] = n

    def known(self, unit):
        q = unit.qualname
        require(self.w.keys.get(q) == [unit] and q not in self.w.lens.ambiguous, "ambiguous")
        require(unit.module_qualname not in self.w.tainted, "tainted")

    def module(self, m):
        u = self.modules.get(m)
        require(u and m not in self.blocked and "__getattr__" not in u.local_vars, "module")
        self.known(u)
        return u

    def source(self, u, key):
        self.known(u)
        require((u.qualname, key) not in self.global_writes, "namespace")
        return one(self.declared.get((u.qualname, key), ()), "declaration")

    def imported(self, mod, key, *, module):
        u = self.module(mod)
        require((mod, key) not in self.global_writes, "namespace")
        op = self.w.single(u, key)
        require(isinstance(op, ir.IRImportStmt) and op.target_var == key, "import")
        tree = self.w.lens.modules[mod]
        node = one(
            (
                n
                for n in tree.body
                if isinstance(n, (ast.Import, ast.ImportFrom)) and _span(n) == _span(op)
            ),
            "direct-import",
        )
        if isinstance(node, ast.Import):
            match = one(
                (a for a in node.names if (a.asname or a.name.split(".")[0]) == key),
                "import-alias",
            )
            require(
                module
                and not op.relative_level
                and not op.imported_symbol
                and match.name == op.module_qualname,
                "module-import",
            )
            path = match.name if match.asname else match.name.split(".")[0]
        else:
            match = one((a for a in node.names if (a.asname or a.name) == key), "from-alias")
            require(
                node.level == op.relative_level
                and (node.module or "") == op.module_qualname
                and op.imported_symbol == match.name != "*",
                "from-import",
            )
            base = resolve_relative_qualname(
                mod, mod in self.w.lens.packages, node.module, node.level
            )
            require(base and base in self.modules, "absolute")
            path = base + "." + match.name
            if module:
                p = self.module(base)
                require(
                    base in self.w.lens.packages
                    and not self.w.binding.get((p.scope_id, match.name)),
                    "shadowed-submodule",
                )
            else:
                require(path not in self.modules, "submodule")
        require(self.w.lens.imports[mod].get(key) == path, "import-origin")
        if module:
            self.module(path)
        return path, op

    def visible(self, host, key):
        if host.kind is ir.ScopeKind.MODULE:
            return
        require(
            key in host.global_vars
            and key not in host.local_vars | host.cell_vars | host.free_vars,
            "shadowed",
        )

    def table(self, host, it, expr):
        mod = host.module_qualname
        path = []
        if isinstance(expr, ast.Attribute):
            base = direct(expr.value)
            require(base, "module-root")
            self.visible(host, base)
            m, imp = self.imported(mod, base, module=True)
            load = self.w.single(host, it.operand_var)
            require(
                isinstance(load, ir.IRLoadAttr)
                and load.base_var == base
                and load.attr_name == expr.attr
                and _span(load) == _span(expr)
                and load.stmt_id < it.stmt_id,
                "load",
            )
            key = expr.attr
            path.extend([hop("import-module", imp, m), hop("read-table", load, m + "." + key)])
        else:
            key = direct(expr)
            require(key and it.operand_var == key, "table-name")
            self.visible(host, key)
            m = mod
            if isinstance(self.w.single(self.module(m), key), ir.IRImportStmt):
                owner, imp = self.imported(m, key, module=False)
                m, _, key = owner.rpartition(".")
                path.append(hop("import-table", imp, owner))
        u = self.module(m)
        table = self.w.single(u, key)
        require(
            isinstance(table, ir.IRAllocObj)
            and table.alloc_kind in ("list", "tuple")
            and not table.key_vars,
            "literal",
        )
        decl = self.source(u, key)
        require(
            isinstance(decl, ast.Assign)
            and isinstance(decl.value, ast.List if table.alloc_kind == "list" else ast.Tuple),
            "literal-source",
        )
        require(
            _span(decl.value) == _span(table)
            and 0 < len(table.elem_vars) == len(decl.value.elts) <= MAX_ITEMS,
            "width",
        )
        require(tuple(direct(e) for e in decl.value.elts) == table.elem_vars, "elements")
        if host.kind is ir.ScopeKind.MODULE and u is host:
            require(table.stmt_id < it.stmt_id, "phase")
        ns = m + "." + key
        self.uses(m, key, decl)
        return u, table, ns, tuple(path)

    def uses(self, m, key, decl):
        """Veto explicit escapes and writes. Indirect mutation remains an open condition."""
        if (m, key) in self.cache:
            require(self.cache[m, key], "escape")
            return
        self.cache[m, key] = False
        q = m + "." + key
        for name, tree in self.w.lens.modules.items():
            imports = self.w.lens.imports[name]
            aliases = {k for k, v in imports.items() if v == q}
            local = {k for k, v in imports.items() if v == m}
            if name == m:
                aliases.add(key)
            if not aliases and not local:
                continue
            for n in ast.walk(tree):
                if n is decl.targets[0]:
                    continue
                if direct(n) in aliases or (
                    isinstance(n, ast.Attribute) and direct(n.value) in local and n.attr == key
                ):
                    p = self.parents.get(n)
                    require(
                        isinstance(p, ast.For) and p.iter is n and isinstance(n.ctx, ast.Load),
                        "escape",
                    )
                if (
                    isinstance(n, ast.Call)
                    and direct(n.func) in {"setattr", "delattr"}
                    and len(n.args) >= 2
                    and direct(n.args[0]) in local
                ):
                    require(
                        isinstance(n.args[1], ast.Constant) and n.args[1].value != key,
                        "computed-write",
                    )
        self.cache[m, key] = True

    def choose(self, m, table, key):
        use = self.w.single(m, key)
        require(use and use.stmt_id < table.stmt_id, "definition-order")
        steps = []
        if isinstance(use, ir.IRImportStmt):
            q, op = self.imported(m.qualname, key, module=False)
            steps.append(hop("import-item", op, q))
            parent, _, key = q.rpartition(".")
            m = self.module(parent)
            use = self.w.single(m, key)
        decl = self.source(m, key)
        require(
            isinstance(use, (ir.IRClassDef, ir.IRFuncDef))
            and not use.decorator_vars
            and not decl.decorator_list
            and _span(decl) == _span(use),
            "transformed-item",
        )
        unit = self.w.units[use.child_scope_id]
        self.known(unit)
        require(
            unit.parent_scope_id == m.scope_id and unit.qualname == m.qualname + "." + key,
            "declared-item",
        )
        if isinstance(use, ir.IRFuncDef):
            require(
                isinstance(decl, ast.FunctionDef) and not use.is_async and not use.is_generator,
                "generator",
            )
            return (
                Member(unit, "function", False),
                False,
                (hop("define-item", use, unit.qualname), *steps),
            )
        cls = unit.qualname
        seq = self.w.order(cls)
        require(
            self.w.lineage_ok(cls) and seq and seq[0] == cls and len(seq) <= MAX_CHAIN,
            "c3",
        )
        chain = []
        for q in seq:
            owner = self.w.classes[q]
            self.known(owner)
            mod = self.module(owner.module_qualname)
            key = q.rsplit(".", 1)[1]
            decl = self.source(mod, key)
            op = self.w.single(mod, key)
            require(
                isinstance(op, ir.IRClassDef)
                and op.child_scope_id == owner.scope_id
                and not op.decorator_vars
                and not op.metaclass_var
                and not op.keyword_vars
                and not op.is_dataclass
                and not op.is_enum,
                "class",
            )
            require(
                isinstance(decl, ast.ClassDef)
                and not decl.decorator_list
                and not decl.keywords
                and _span(decl) == _span(op),
                "class-source",
            )
            require(
                not owner.local_vars.intersection(
                    {
                        "__new__",
                        "__init_subclass__",
                        "__mro_entries__",
                        "__class_getitem__",
                    }
                ),
                "custom-layout",
            )
            for base in decl.bases:
                root = base.value if isinstance(base, ast.Attribute) else base
                label = direct(root)
                require(label, "class-base")
                parent = self.w.single(mod, label)
                if label == "object":
                    require(
                        isinstance(base, ast.Name) and not parent and label not in mod.local_vars,
                        "object",
                    )
                    continue
                require(
                    isinstance(parent, (ir.IRClassDef, ir.IRImportStmt))
                    and parent.stmt_id < op.stmt_id,
                    "base-order",
                )
                require(
                    self.w.symbol(mod.qualname, base, self.w.classes) in seq[seq.index(q) + 1 :],
                    "base-identity",
                )
            chain.append(hop("layout", op, q))
        init = self.w.member(cls, "__init__")
        require(init and not init.guarded and init.binding == "method", "initializer")
        dst = init.scope
        self.known(dst)
        own = self.w.units[dst.parent_scope_id]
        fn = self.w.single(own, "__init__")
        require(
            own.qualname in seq
            and isinstance(fn, ir.IRFuncDef)
            and fn.child_scope_id == dst.scope_id
            and not fn.decorator_vars
            and not fn.is_async
            and not fn.is_generator,
            "method",
        )
        require(
            all(
                "__init__" not in self.w.classes[q].local_vars
                for q in seq[: seq.index(own.qualname)]
            ),
            "hidden",
        )
        tree = self.w.lens.classes[own.qualname]
        require(
            sum(
                isinstance(n, ast.FunctionDef)
                and n.name == "__init__"
                and not n.decorator_list
                and _span(n) == _span(fn)
                for n in tree.body
            )
            == 1,
            "method-source",
        )
        return init, True, (*chain, *steps, hop("initializer", fn, dst.qualname))

    def site(self, u, op):
        self.known(u)
        self.module(u.module_qualname)
        if u.kind is ir.ScopeKind.MODULE:
            root = self.w.lens.modules[u.module_qualname]
        else:
            info = self.w.lens.defs.get(u.qualname)
            require(info and isinstance(info.node, ast.FunctionDef), "host")
            root = info.node
        require(op.stmt_id not in u.compiler_only_dispatch_ids, "compiler")
        cp = self.w.single(u, op.func_var)
        require(isinstance(cp, ir.IRCopyVar) and not cp.may_read_unbound, "copy")
        require(cp.target not in u.cell_vars | u.free_vars, "capture")
        nextop = self.w.single(u, cp.source)
        require(
            isinstance(nextop, ops.IRUnaryOp)
            and nextop.op is ops.UnaryOpKind.ITER_NEXT
            and not nextop.is_async_iteration,
            "advance",
        )
        init = self.w.single(u, nextop.operand_var)
        require(
            isinstance(init, ops.IRUnaryOp)
            and init.op is ops.UnaryOpKind.ITER_INIT
            and not init.is_async_iteration,
            "iterator",
        )
        require(init.stmt_id < nextop.stmt_id < cp.stmt_id < op.stmt_id, "sequence")
        loop = one(
            (n for n in body(root) if isinstance(n, ast.For) and _span(n) == _span(nextop)),
            "loop",
        )
        require(
            direct(loop.target) == cp.target
            and _span(loop.target) == _span(cp)
            and _span(loop.iter) == _span(init),
            "target",
        )
        call = one(
            (n for n in body(loop) if isinstance(n, ast.Call) and _span(n) == _span(op)),
            "inside",
        )
        require(
            direct(call.func) == op.func_var
            and len(call.args) == len(op.pos_args)
            and tuple(kw.arg for kw in call.keywords) == tuple(k for k, _ in op.kw_args),
            "call",
        )
        params = arguments(op)
        require(params is not None, "unknown-pack")
        m, alloc, name, dep = self.table(u, init, loop.iter)
        self.stats["roots"] += 1
        steps = (
            hop("literal-sequence", alloc, name),
            *dep,
            hop("iter-init", init, name),
            hop("iter-next", nextop, name),
            hop("copy", cp, cp.target),
        )
        gaps = [
            "host-entry",
            "branch",
            "iteration-order",
            "runtime-dispatch",
            "namespace-stability",
        ]
        if alloc.alloc_kind == "list":
            gaps.append("mutable-container")
        if dep:
            gaps.append("import-state")
        for key in dict.fromkeys(alloc.elem_vars):
            self.stats["considered"] += 1
            try:
                mem, method, head = self.choose(m, alloc, key)
                result = bind(mem, op, None, params, bound=method)
                if result is None or (method and not result[0]):
                    self.stats["rejected_arity"] += 1
                    continue
                self.stats["native_binds"] += 1
                dst = mem.scope.qualname
                path = (*head, *steps, hop("bind", op, dst))
                tags = tuple(sorted(gaps + (["normal-construction"] if method else [])))
                row = Candidate(
                    u.qualname,
                    dst,
                    _span(op),
                    op.stmt_id,
                    "literal.class" if method else "literal.function",
                    "structural",
                    path,
                    tags,
                )
                require(not reason(self.w, row) and signed_target(row), "address")
                yield row
            except Refused as exc:
                self.stats["refused_" + str(exc)] += 1

    def scan(self, focus=None):
        result = set()
        for sid, (u, op) in self.w.layout.items():
            if focus is not None and sid not in focus:
                continue
            if not isinstance(op, ir.IRCallStmt) or not op.func_var.isidentifier():
                continue
            cp = self.w.single(u, op.func_var)
            if not isinstance(cp, ir.IRCopyVar):
                continue
            delivery = self.w.single(u, cp.source)
            if (
                not isinstance(delivery, ops.IRUnaryOp)
                or delivery.op is not ops.UnaryOpKind.ITER_NEXT
            ):
                continue
            self.stats["searched"] += 1
            try:
                result.update(self.site(u, op))
            except Refused as exc:
                self.stats["refused_" + str(exc)] += 1
        self.stats["candidate_paths"] = len(result)
        return sorted(result)


def guard(engine, row):
    """Veto a stale or closed bridge after directed replay, without creating a value.

    Only _resolve's current, re-enumerated row is eligible. The source scanner
    already rejected contradictory declarations, imports and argument shapes.
    Replay the identity-bearing steps against the original world as a second
    check. No step authorizes an entry or a result.
    """
    from pythonstan.tcb_core.gates.witness_table_v31 import var

    w, ev = engine.world, engine.ev
    require(
        not reason(w, row) and signed_target(row) and row.level == "structural",
        "literal-location",
    )
    require(
        row.family in ("literal.class", "literal.function") and row.gaps,
        "literal-family",
    )
    host, call = w.layout[row.statement]
    require(call.stmt_id not in ev.closed, "closed-literal-call")
    require(host.module_qualname not in ev.polluted, "literal-host")
    require(var(host.scope_id, call.func_var) not in ev.known, "closed-literal-operand")
    (target,) = w.keys[row.target]
    require(
        target.kind is ir.ScopeKind.FUNCTION and target.module_qualname not in ev.polluted,
        "literal-target",
    )
    chain = []
    steps = {}
    for step in row.path:
        u, op = w.layout[step.site]
        require(u.module_qualname not in ev.polluted, "literal-owner")
        if step.operation == "layout":
            require(
                isinstance(op, ir.IRClassDef)
                and w.units[op.child_scope_id].qualname == step.symbol,
                "literal-class",
            )
            chain.append(step.symbol)
        else:
            require(step.operation not in steps, "literal-duplicate")
            steps[step.operation] = (u, op, step.symbol)
        if step.operation in {"read-table", "iter-init", "iter-next", "copy"}:
            require(u is host and hasattr(op, "target"), "literal-local")
            place = var(u.scope_id, op.target)
            require(place not in ev.known and place not in ev.blocked, "literal-bridge")
    needed = {"literal-sequence", "iter-init", "iter-next", "copy", "bind"}
    require(needed <= steps.keys() and row.path[-1].operation == "bind", "literal-chain")
    owner, table, key = steps["literal-sequence"]
    require(
        isinstance(table, ir.IRAllocObj)
        and table.alloc_kind in ("list", "tuple")
        and key == owner.qualname + "." + table.target,
        "literal-table",
    )
    require(w.single(owner, table.target) is table, "literal-declaration")
    _, advance, last = steps["iter-next"]
    _, begin, start = steps["iter-init"]
    _, local, name = steps["copy"]
    require(
        isinstance(begin, ops.IRUnaryOp)
        and begin.op is ops.UnaryOpKind.ITER_INIT
        and start == last == key,
        "literal-init",
    )
    require(
        isinstance(advance, ops.IRUnaryOp)
        and advance.op is ops.UnaryOpKind.ITER_NEXT
        and advance.operand_var == begin.target,
        "literal-next",
    )
    require(
        isinstance(local, ir.IRCopyVar)
        and local.source == advance.target
        and local.target == name == call.func_var
        and w.single(host, name) is local,
        "literal-alias",
    )
    if "read-table" in steps:
        _, op, q = steps["read-table"]
        require(
            isinstance(op, ir.IRLoadAttr)
            and op.attr_name == table.target
            and begin.operand_var == op.target
            and q == key,
            "literal-reader",
        )
    method = row.family == "literal.class"
    symbol = "initializer" if method else "define-item"
    require(symbol in steps, "literal-member")
    _, definition, q = steps[symbol]
    require(
        isinstance(definition, ir.IRFuncDef)
        and definition.child_scope_id == target.scope_id
        and q == target.qualname,
        "literal-endpoint",
    )
    if method:
        require(
            chain and tuple(chain) == w.order(chain[0]) and w.lineage_ok(chain[0]),
            "literal-layout",
        )
        mem = w.member(chain[0], "__init__")
        require(
            mem and not mem.guarded and mem.binding == "method" and mem.scope is target,
            "literal-dispatch",
        )
    else:
        require(not chain, "literal-function")
