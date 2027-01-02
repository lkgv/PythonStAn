"""Signed positions and bounded lexical bindings for initializer hypotheses."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from functools import lru_cache

from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import bind
from pythonstan.tcb_core.gates.witness_family_v31 import Lineage, _first, _public, norm
from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies, _contents
from pythonstan.tcb_core.gates.witness_reaching_v31 import _dead
from pythonstan.tcb_core.gates.witness_world_v31 import Member

M, F, C = ir.ScopeKind.MODULE, ir.ScopeKind.FUNCTION, ir.ScopeKind.CLASS


def named(term, name):
    return isinstance(term, ast.Name) and term.id == name


def field(term, label):
    return isinstance(term, ast.Attribute) and term.attr == label


def dotted(term):
    parts = []
    while isinstance(term, ast.Attribute):
        parts.append(term.attr)
        term = term.value
    if not isinstance(term, ast.Name):
        return ""
    return ".".join([term.id, *reversed(parts)])


def literal(term):
    if isinstance(term, ast.Constant) and type(term.value) is str:
        return term.value


def inside(node, st):
    left, right = _span(node), _span(st)
    return left[:2] <= right[:2] and right[2:] <= left[2:]


def defaults(fn):
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return {}
    sig = fn.args
    args = (*sig.posonlyargs, *sig.args)
    pos = zip(args[len(args) - len(sig.defaults) :], sig.defaults, strict=True)
    named_args = zip(sig.kwonlyargs, sig.kw_defaults, strict=True)
    return {a.arg: value for a, value in (*pos, *named_args) if value is not None}


class Index:
    """No annotations or suffix matches. Scope ownership comes from the lowering."""

    def __init__(self, w):
        self.w = w
        # Keep the symbol cache local to this publication.
        self.allow = lru_cache(maxsize=16384)(_public)
        self.chain = Lineage(w, self.allow)
        self.bodies = Bodies(w, None, self.allow)
        self.stat = Counter()
        self.mods = {
            u.qualname: u for u in w.units.values() if u.kind is M and len(w.keys[u.qualname]) == 1
        }
        self.classes = {
            norm(c): c for c in w.classes if self.chain.classes.get(norm(c)) == c and self.allow(c)
        }
        self.functions = {
            norm(q): q
            for q in w.lens.defs
            if self.allow(q) and len(w.keys[q]) == 1 and w.name(q) == q
        }
        self.units = {}
        self.trees = {}
        self.owned = {}
        self.writes = defaultdict(list)
        self.fields = defaultdict(list)
        self.returns = defaultdict(list)
        self.loads = defaultdict(set)
        self.stmts = defaultdict(list)
        self.sites = {}
        self.calls = []
        self.dead = {}
        self.global_changes = set()
        self.changed = defaultdict(set)
        self.hops = {}
        self.class_checks = {}
        self.local_roots = {module.partition(".")[0] for module in self.chain.mods}
        self._collect()

    def valid(self, u, n):
        z = _span(n)[:2]
        return not any(d[:2] <= z < d[2:] for d in self.dead[u.module_qualname])

    def find(self, u, term, kind):
        xs = self.stmts.get((u.scope_id, _span(term), kind), ())
        return xs[0] if len(xs) == 1 else None

    def _tree(self, u):
        q = u.qualname
        if u.module_qualname not in self.mods or u.module_qualname not in self.dead:
            return
        if self.mods[u.module_qualname].file_path != u.file_path:
            return
        if len(self.w.keys[q]) != 1 or q in self.w.lens.ambiguous:
            return
        if u.kind is F:
            return self.bodies.get(u)
        if not self.allow(q):
            return
        if u.kind is M:
            return self.w.lens.modules.get(u.module_qualname)
        if u.kind is C and q in self.w.classes:
            return self.w.lens.classes[q]

    def _collect(self):
        changes = []
        for mod, tr in self.w.lens.modules.items():
            if mod in self.mods and self.allow(mod):
                self.dead[mod] = tuple(_span(n) for n in _dead(tr))
        for u in self.w.units.values():
            tree = self._tree(u)
            if tree is None or (u.kind is not M and not self.valid(u, tree)):
                continue
            self.units[u.qualname] = u
            self.trees[u.scope_id] = tree
            parent = self.w.units.get(u.parent_scope_id)
            if u.kind is F and parent and parent.qualname in self.w.classes and _first(u):
                self.owned[u.scope_id] = parent.qualname
            for st in u.stmts:
                if st.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                if isinstance(
                    st,
                    (
                        ir.IRCallStmt,
                        ir.IRReturnStmt,
                        ir.IRLoadAttr,
                        ir.IRAllocObj,
                        ir.IRImportStmt,
                        ir.IRFuncDef,
                        ir.IRClassDef,
                    ),
                ):
                    self.stmts[u.scope_id, _span(st), type(st)].append(st)
                if isinstance(st, ir.IRLoadAttr) and st.base_var.isidentifier():
                    self.loads[u.scope_id, st.base_var].add(st.attr_name)
            for term in _contents(tree):
                if isinstance(term, ast.Global):
                    self.global_changes.update((u.module_qualname, name) for name in term.names)
                    continue
                if not isinstance(
                    term, (ast.Call, ast.Return, ast.Assign, ast.AnnAssign, ast.Attribute)
                ):
                    continue
                if not self.valid(u, term):
                    continue
                if isinstance(term, ast.Call):
                    if (
                        isinstance(term.func, ast.Name)
                        and term.func.id in ("setattr", "delattr")
                        and len(term.args) >= 2
                    ):
                        changes.append((u, term.args[0], literal(term.args[1])))
                    st = self.find(u, term, ir.IRCallStmt)
                    if st and self._callee(u, st, term):
                        self.sites[st.stmt_id] = term
                        if u.kind is F:
                            self.calls.append((u, st, term))
                elif isinstance(term, ast.Return) and term.value:
                    ret = self.find(u, term, ir.IRReturnStmt) or self.find(
                        u, term.value, ir.IRReturnStmt
                    )
                    if ret:
                        self.returns[u.scope_id].append((term.value, ret))
                elif isinstance(term, (ast.Assign, ast.AnnAssign)) and term.value:
                    self._assignment(u, term)
                elif isinstance(term, ast.Attribute) and isinstance(term.ctx, ast.Load):
                    base = dotted(term.value)
                    if base:
                        self.loads[u.scope_id, base].add(term.attr)
                elif isinstance(term, ast.Attribute):
                    changes.append((u, term.value, term.attr))
        for u, value, key in changes:
            if isinstance(value, ast.Name) and value.id == _first(u):
                owner = self.owned.get(u.scope_id)
                if owner and (
                    key == "__class__"
                    or (
                        key in ("__new__", "__init__", "__bases__")
                        and (m := self.method(u))
                        and m.binding == "classmethod"
                    )
                ):
                    self.changed[owner].add(key)
                continue
            for _ in range(4):
                if ref := self.entry(u, value, self.classes):
                    self.changed[ref[0]].add(key)
                    break
                if not isinstance(value, ast.Name):
                    break
                owner = self.scope(u, value.id)
                if not owner:
                    break
                assigned = self.assignment(owner, value.id, value if owner is u else None)
                if not assigned:
                    break
                u, value = owner, assigned[0]
        self.stat.update(scopes=len(self.units), calls=len(self.calls))

    def replaced(self, cls, label):
        return any(self.changed.get(c, set()) & {label, None} for c in self.chain.local_order(cls))

    def _assignment(self, u, term):
        targets = term.targets if isinstance(term, ast.Assign) else (term.target,)
        for target in targets:
            if isinstance(target, ast.Name):
                self.writes[u.scope_id, target.id].append((term, target, term.value))
            elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(
                term.value, (ast.Tuple, ast.List)
            ):
                rhs = term.value
                if len(target.elts) != len(rhs.elts) or any(
                    isinstance(x, ast.Starred) for x in (*target.elts, *rhs.elts)
                ):
                    continue
                for dst, value in zip(target.elts, rhs.elts, strict=True):
                    if isinstance(dst, ast.Name):
                        self.writes[u.scope_id, dst.id].append((term, dst, value))
            elif (
                isinstance(target, ast.Attribute)
                and named(target.value, _first(u))
                and u.scope_id in self.owned
            ):
                found = [
                    s
                    for s in u.stmts
                    if isinstance(s, ir.IRStoreAttr)
                    and s.attr_name == target.attr
                    and s.base_var == _first(u)
                    and inside(term, s)
                ]
                if len(found) == 1:
                    self.fields[self.owned[u.scope_id], target.attr].append(
                        (u, found[0], term.value)
                    )

    def _callee(self, u, st, node, depth=0):
        if st.generator_body is not None or st.subscript_delete is not None:
            return False
        if tuple(k.arg for k in node.keywords) != tuple(k for k, _ in st.kw_args):
            return False
        if tuple(isinstance(x, ast.Starred) for x in node.args) != tuple(
            flag for _, flag in st.pos_args
        ):
            return False
        return self.operand(u, st.func_var, node.func, depth)

    def operand(self, u, label, f, depth=0):
        """Check the actual lowered operand, including every nested receiver."""
        if depth > 10:
            return False
        if isinstance(f, ast.Name) and f.id == label:
            return True
        if isinstance(f, (ast.IfExp, ast.BoolOp)):
            copies = self.w.binding.get((u.scope_id, label), ())
            return bool(copies and all(inside(f, x) for x in copies))
        load = self.w.single(u, label)
        if not load or _span(load) != _span(f) or load.stmt_id in u.compiler_only_dispatch_ids:
            return False
        if load.span.file_path != u.file_path:
            return False
        if self.w.ctx is not None:
            pair = self.w.ctx.by_stmt.get(load.stmt_id)
            if not pair or pair[0] is not u or pair[1] is not load:
                return False
        if isinstance(f, ast.Name):
            return isinstance(load, ir.IRCopyVar) and load.source == f.id and label.startswith("$")
        if isinstance(f, ast.Attribute):
            return (
                isinstance(load, ir.IRLoadAttr)
                and load.attr_name == f.attr
                and self.operand(u, load.base_var, f.value, depth + 1)
            )
        return (
            isinstance(f, ast.Call)
            and isinstance(load, ir.IRCallStmt)
            and self._callee(u, load, f, depth + 1)
        )

    def scope(self, u, key):
        if key in u.free_vars:
            return self.bodies.source_owner(u, key)
        if key in u.local_vars:
            return u
        if u.kind in (M, C) or key in u.global_vars:
            return self.mods[u.module_qualname]

    def builtin(self, u, key):
        return (
            key not in u.local_vars | u.free_vars
            and (u.module_qualname, key) not in self.global_changes
            and not self.w.binding.get((self.mods[u.module_qualname].scope_id, key))
        )

    def method(self, u):
        owner = self.owned.get(u.scope_id)
        if not owner or self.w.binding.get((u.scope_id, _first(u))):
            return
        label = u.qualname.rpartition(".")[2]
        if self.replaced(owner, label):
            return
        m = self.chain.member(owner, label)
        node = self.trees[u.scope_id]
        if m and m.scope is u:
            if m.binding == "method" and not node.decorator_list:
                return m
            if m.binding in ("classmethod", "property") and len(node.decorator_list) == 1:
                dec = node.decorator_list[0]
                cls = self.w.classes[owner]
                if named(dec, m.binding) and self.builtin(cls, m.binding):
                    return m
                marker = self.external(self.mods[u.module_qualname], dec)
                if marker == "builtins." + m.binding:
                    return m
                if m.binding == "property" and marker and marker.endswith(".cached_property"):
                    return m
        if isinstance(node, ast.FunctionDef) and len(node.decorator_list) == 1:
            marker = self.external(self.mods[u.module_qualname], node.decorator_list[0])
            if marker == "contextlib.contextmanager":
                return Member(u, "method", True)

    def assignment(self, u, key, use=None):
        rows = self.writes.get((u.scope_id, key), ())
        if len(rows) != 1:
            return
        stmt, target, rhs = rows[0]
        if use and _span(stmt)[2:] > _span(use)[:2]:
            return
        written = self.w.binding.get((u.scope_id, key), ())
        if not written or not all(inside(stmt, s) for s in written):
            return
        op = written[-1]
        if isinstance(stmt.value, (ast.List, ast.Tuple)) and rhs is not stmt.value:
            if not isinstance(op, ir.IRCopyVar) or _span(target) != _span(op):
                return
            extract = self.w.single(u, op.source)
            if not isinstance(extract, ir.IRLoadSubscr):
                return
            unpack = self.w.single(u, extract.base_var)
            if (
                not isinstance(unpack, ir.IRCallStmt)
                or unpack.func_var != "$opaque_unpack"
                or len(unpack.pos_args) != 1
            ):
                return
            origin = self.w.single(u, unpack.pos_args[0][0])
            if not isinstance(origin, ir.IRAllocObj) or _span(origin) != _span(stmt.value):
                return
            if len(origin.elem_vars) != len(stmt.value.elts):
                return
        elif (
            isinstance(rhs, ast.Name)
            and (not isinstance(op, ir.IRCopyVar) or op.source != rhs.id)
            or isinstance(rhs, ast.Attribute)
            and (
                not isinstance(op, ir.IRLoadAttr)
                or op.attr_name != rhs.attr
                or _span(op) != _span(rhs)
            )
        ):
            return
        return rhs, op.stmt_id

    def imported(self, u, key, st):
        if not isinstance(st, ir.IRImportStmt) or st.target_var != key or st.imported_symbol == "*":
            return
        mod = resolve_relative_qualname(
            u.module_qualname,
            u.module_qualname in self.w.lens.packages,
            st.module_qualname,
            st.relative_level,
        )
        if not mod:
            return
        if st.imported_symbol:
            return mod + "." + st.imported_symbol
        return mod if mod.split(".")[0] != key else key

    def external(self, u, term, steps=None):
        """A unique lexical import, optionally through a chain of local exports."""
        raw = dotted(term)
        if not raw:
            return
        key, sep, tail = raw.partition(".")
        owner = self.scope(u, key)
        seen = set()
        while owner and len(seen) < 6:
            pair = (owner.qualname, key)
            if pair in seen or (owner.module_qualname, key) in self.global_changes:
                return
            seen.add(pair)
            op = self.w.single(owner, key)
            target = self.imported(owner, key, op)
            if (
                not target
                or op.stmt_id in owner.compiler_only_dispatch_ids
                or not self.valid(owner, op)
            ):
                return
            if owner is u and _span(op)[:2] >= _span(term)[:2]:
                return
            if owner.kind is M and self.w.lens.imports.get(owner.qualname, {}).get(key) != target:
                return
            if steps is not None:
                steps.append(op.stmt_id)
            label = norm(target + sep + tail)
            if label.partition(".")[0] not in self.local_roots:
                return label
            path, _, key = label.rpartition(".")
            owner = self.mods.get(self.chain.mods.get(path))
            sep = tail = ""

    def _lazy(self, u, key, target):
        """A companion live export map is required for a checking-only import."""
        mod, _, leaf = target.rpartition(".")
        if leaf != key:
            return
        for stmt in self.w.lens.modules[u.module_qualname].body:
            if not isinstance(stmt, (ast.Expr, ast.Assign)) or not isinstance(stmt.value, ast.Call):
                continue
            call = self.find(u, stmt.value, ir.IRCallStmt)
            if not call or call.stmt_id not in self.sites:
                continue
            for kw in stmt.value.keywords:
                if not isinstance(kw.value, ast.Dict):
                    continue
                for k, v in zip(kw.value.keys, kw.value.values, strict=True):
                    if (
                        literal(k) == mod
                        and isinstance(v, (ast.Tuple, ast.List, ast.Set))
                        and any(literal(x) == leaf for x in v.elts)
                    ):
                        return call.stmt_id

    def lookup(self, symbol, table, steps=None):
        raw = norm(symbol)
        seen = set()
        while raw not in seen and len(seen) < 8:
            seen.add(raw)
            if raw in table:
                return table[raw]
            path, _, leaf = raw.rpartition(".")
            mod = self.chain.mods.get(path)
            if not mod or mod not in self.mods or (mod, leaf) in self.global_changes:
                return
            u = self.mods[mod]
            original = self.w.single(u, leaf)
            if isinstance(original, ir.IRCopyVar) and not original.may_read_unbound:
                copy = self.assignment(u, leaf)
                if not copy or not named(copy[0], original.source):
                    return
                source = self.w.binding.get((u.scope_id, original.source), ())
                if (
                    not source
                    or not isinstance(source[0], ir.IRClassDef)
                    or _span(source[0])[2:] > _span(original)[:2]
                ):
                    return
                prior = mod + "." + original.source
            else:
                prior = self.imported(u, leaf, original)
                if not prior:
                    return
                if self.w.lens.imports.get(mod, {}).get(leaf) != prior:
                    site = self._lazy(u, leaf, prior)
                    if site is None:
                        return
                    if steps is not None:
                        steps.append(site)
            if steps is not None:
                steps.append(original.stmt_id)
            raw = norm(prior)

    def entry(self, u, expr, table):
        label = dotted(expr)
        if not label:
            return
        key, sep, tail = label.partition(".")
        owner = self.scope(u, key)
        if not owner or (owner.module_qualname, key) in self.global_changes:
            return
        op = self.w.single(owner, key)
        if not op and table is self.classes:
            op = self.declaration(owner, key)
        if not op or op.stmt_id in owner.compiler_only_dispatch_ids:
            return
        if owner is u and _span(op)[:2] >= _span(expr)[:2]:
            return
        if isinstance(op, (ir.IRClassDef, ir.IRFuncDef)):
            if tail:
                return
            child = self.w.units.get(op.child_scope_id)
            if child and table.get(norm(child.qualname)) == child.qualname:
                return child.qualname, op.stmt_id
        if st := self.imported(owner, key, op):
            steps = []
            sym = self.lookup(st + sep + tail, table, steps)
            if sym:
                self.hops[op.stmt_id, sym] = tuple(steps)
                return sym, op.stmt_id

    def _preserves(self, module, dec):
        if not isinstance(dec, ast.Call) or any(isinstance(x, ast.Starred) for x in dec.args):
            return
        if any(kw.arg is None for kw in dec.keywords):
            return
        fn = None
        if isinstance(dec.func, ast.Name):
            ref = self.entry(module, dec.func, self.functions)
            unit = ref and self.units.get(ref[0])
            if unit and not self.trees[unit.scope_id].decorator_list:
                fn = Member(unit, "function", False)
        elif isinstance(dec.func, ast.Attribute) and isinstance(dec.func.value, ast.Name):
            cls = self.classes.get(norm(module.qualname + "." + dec.func.value.id))
            if cls:
                m = self.chain.member(cls, dec.func.attr)
                if m and m.binding == "classmethod" and m.scope.qualname in self.units:
                    fn = m
        if not fn:
            return
        shape = ((None,) * len(dec.args), tuple((kw.arg, None) for kw in dec.keywords))
        if not bind(fn, None, None, shape, bound=fn.binding == "classmethod"):
            return
        result = self.returns.get(fn.scope.scope_id, ())
        if len(result) != 1:
            return
        value, _ = result[0]
        if not isinstance(value, ast.Name):
            return
        op = self.w.single(fn.scope, value.id)
        if not isinstance(op, ir.IRFuncDef) or op.decorator_vars:
            return
        inner = self.w.units.get(op.child_scope_id)
        if not inner or not _first(inner) or self.w.binding.get((inner.scope_id, _first(inner))):
            return
        if not bind(Member(inner, "function", False), None, None, ((None,), ()), bound=False):
            return
        returns = self.returns.get(inner.scope_id, ())
        if not returns or not all(named(x, _first(inner)) for x, ret in returns):
            return
        if any(
            isinstance(s, ir.IRStoreAttr)
            and s.attr_name in {"__init__", "__new__", "__bases__", "__class__"}
            for s in inner.stmts
        ):
            return
        tree = self.trees.get(inner.scope_id)
        if not tree:
            return
        if any(
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("setattr", "delattr")
            and n.args
            and named(n.args[0], _first(inner))
            for n in _contents(tree)
        ):
            return
        return op.stmt_id

    def declaration(self, u, key, *, factory=False):
        rows = self.w.binding.get((u.scope_id, key), ())
        if len(rows) != 2 or not isinstance(rows[0], ir.IRClassDef):
            return
        decl, applied = rows
        cls = self.w.units.get(decl.child_scope_id)
        if u.kind is not M or not cls or cls.qualname not in self.w.classes:
            return
        tree = self.w.lens.classes[cls.qualname]
        if tree.name != key or decl.target_var != key or _span(tree) != _span(decl):
            return
        if len(tree.decorator_list) != 1 or len(decl.decorator_vars) != 1:
            return
        if not isinstance(applied, ir.IRCallStmt) or applied.target != key or applied.kw_args:
            return
        if applied.pos_args != ((key, False),) or applied.func_var != decl.decorator_vars[0]:
            return
        dec = tree.decorator_list[0]
        if _span(applied) != _span(dec):
            return
        symbol = self.external(u, dec)
        checks = [applied.stmt_id]
        if symbol in ("functools.total_ordering", "enum.unique"):
            pass
        elif factory and symbol and field(dec, "register"):
            # An outside registry is a conditional identity assumption.
            # Never license a bare reference from this fact.
            checks.append(decl.stmt_id)
        elif (site := self._preserves(u, dec)) is not None:
            checks.append(site)
        else:
            return
        self.class_checks[cls.qualname] = tuple(checks)
        return decl

    def class_terms(self, cls, label):
        """First declaration wins. A shadowed slot does not expose a base value."""
        if self.replaced(cls, label):
            return
        for name in self.chain.local_order(cls):
            unit = self.w.classes[name]
            if not self.w.binding.get((unit.scope_id, label)):
                continue
            assigned = self.assignment(unit, label)
            if assigned:
                value, sid = assigned
                source = self.mods[unit.module_qualname] if named(value, label) else unit
                yield source, value, sid
            return

    def class_member(self, cls, *, factory=False):
        """Select the first direct Python initializer in a signed C3 prefix."""
        if self.classes.get(norm(cls)) != cls or cls not in self.units:
            return
        member = self.chain.member(cls, "__init__")
        if not member or member.binding != "method":
            return
        target = member.scope
        if target.qualname not in self.units or self.units[target.qualname] is not target:
            return
        node = self.trees.get(target.scope_id)
        if not isinstance(node, ast.FunctionDef) or node.decorator_list or node.name != "__init__":
            return
        for q in self.chain.local_order(cls):
            if "__new__" in self.w.classes[q].local_vars:
                return
            if self.changed.get(q, set()) & {None, "__init__", "__new__", "__bases__", "__class__"}:
                return
        for q in self.chain.order(cls):
            if q not in self.units or q not in self.w.classes:
                return
            unit = self.w.classes[q]
            tree = self.w.lens.classes[q]
            if tree.keywords or "__new__" in unit.local_vars or "__class__" in unit.local_vars:
                return
            host, decl = self.w.definitions.get(q, (None, None))
            if not host or host.kind is not M or decl.child_scope_id != unit.scope_id:
                return
            if (host.module_qualname, tree.name) in self.global_changes:
                return
            if not tree.decorator_list:
                if self.w.single(host, tree.name) is not decl:
                    return
            elif self.declaration(host, tree.name, factory=factory) is not decl:
                return
            if target.parent_scope_id == unit.scope_id:
                st = self.w.single(unit, "__init__")
                if not isinstance(st, ir.IRFuncDef) or st.child_scope_id != target.scope_id:
                    return
                if st.decorator_vars or st.is_async or st.is_generator or _span(st) != _span(node):
                    return
                return member
