"""Side conditions for a registration witness under ordinary builtin semantics."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_evidence_v31 import Step


class Refused(Exception):
    """No positive evidence on this particular path."""


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def single(seq, reason):
    it = iter(seq)
    item = next(it, None)
    require(item is not None and next(it, None) is None, reason)
    return item


def name(expr):
    return expr.id if isinstance(expr, ast.Name) else None


def _literal(n):
    return n.value if isinstance(n, ast.Constant) and type(n.value) is str else None


def _writes(n):
    return isinstance(getattr(n, "ctx", None), (ast.Store, ast.Del))


def _inside(nodes, point):
    return any(_span(n)[:2] <= point < _span(n)[2:] for n in nodes)


def _qualified(lens, unit, node):
    if isinstance(node, ast.Name):
        return lens.imports[unit.module_qualname].get(node.id)
    if isinstance(node, ast.Attribute):
        owner = _qualified(lens, unit, node.value)
        if owner:
            return owner + "." + node.attr
    return None


@dataclass(frozen=True, slots=True)
class Restore:
    owner: ir.IRScopeUnit
    helper: ir.IRScopeUnit
    save: ir.IRCallStmt
    restore: ir.IRStoreAttr
    before: int


class Guards:
    def __init__(self, registry):
        self.r = registry
        self.world = registry.world
        self.lens = self.world.lens
        self.impure = set()
        self.external = defaultdict(list)
        self.mutable_code = set()
        self.strings = set()
        self.impossible = defaultdict(list)
        self.indexed = False
        self.safe_attributes = set()
        self.replacements = set()
        self.exposed = set()

    def _syntax(self, mod, node):
        if isinstance(node, ast.Constant):
            if type(node.value) is str and node.value.isidentifier():
                self.strings.add(node.value)
        elif isinstance(node, ast.Global):
            self.impure.update((mod, key) for key in node.names)
        elif isinstance(node, ast.If) and isinstance(node.test, ast.Constant):
            self.impossible[mod].extend(node.orelse if node.test.value else node.body)
        elif isinstance(node, ast.While) and isinstance(node.test, ast.Constant):
            if not node.test.value:
                self.impossible[mod].extend(node.body)
        else:
            self._effects(mod, node)

    def _effects(self, mod, node):
        if isinstance(node, ast.Attribute) and _writes(node):
            if isinstance(node.ctx, ast.Del):
                self.impure.add(("*", node.attr))
            if node.attr in ("__code__", "__defaults__", "__kwdefaults__"):
                self.mutable_code.add(mod)
        if isinstance(node, ast.Subscript) and _writes(node):
            base = node.value
            if name(base) == "__builtins__" or (
                isinstance(base, ast.Attribute) and base.attr == "__dict__"
            ):
                self.impure.add(("*", _literal(node.slice)))
        if (
            isinstance(node, ast.Call)
            and name(node.func) in ("setattr", "delattr")
            and len(node.args) > 1
        ):
            key = _literal(node.args[1])
            if key:
                self.impure.add(("*", key))
            if key in ("__code__", "__defaults__", "__kwdefaults__"):
                self.mutable_code.add(mod)

    def index(self):
        if self.indexed:
            return
        self.indexed = True
        for mod, tree in self.lens.modules.items():
            self._namespace_use(mod, tree)
            for node in ast.walk(tree):
                self._syntax(mod, node)
        for unit, st in self.world.layout.values():
            if isinstance(st, (ir.IRLoadAttr, ir.IRStoreAttr)):
                self.external[st.attr_name].append((unit, st))
            elif isinstance(st, ir.IRImportStmt) and st.imported_symbol:
                self.external[st.imported_symbol].append((unit, st))

    def live(self, unit, call):
        self.index()
        return not _inside(self.impossible.get(unit.module_qualname, ()), _span(call)[:2])

    def _imports_at(self, aliases, row):
        if isinstance(row, ast.Import):
            for alias in row.names:
                bind = alias.asname or alias.name.partition(".")[0]
                qual = alias.name if alias.asname else bind
                if qual in ("builtins", "__builtin__", "sys", "importlib"):
                    aliases[bind] = qual
        if (
            isinstance(row, ast.ImportFrom)
            and not row.level
            and row.module in ("builtins", "__builtin__")
            and any(a.name in ("__dict__", "__setattr__", "__delattr__") for a in row.names)
        ):
            self.exposed.add("builtins")

    def _terminals(self, mod, row):
        # Within one plain suite an unconditional terminal kills later events.
        for k in ("body", "orelse", "finalbody"):
            suite = getattr(row, k, ())
            if not isinstance(suite, list):
                continue
            for i, item in enumerate(suite):
                if isinstance(item, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    self.impossible[mod].extend(suite[i + 1 :])
                    break

    def _origin_name(self, mod, aliases, node):
        got = aliases.get(node.id)
        if node.id == "__builtins__" or got == "__builtin__":
            return "builtins"
        if got:
            return got
        own = mod + "." + node.id
        return own if own in self.world.classes else None

    def _referred(self, mod, aliases, node):
        if isinstance(node, ast.Name):
            return self._origin_name(mod, aliases, node)
        if isinstance(node, ast.Attribute):
            origin = self._referred(mod, aliases, node.value)
            if origin:
                return origin + "." + node.attr
        if isinstance(node, ast.Subscript):
            key = _literal(node.slice)
            if key and self._referred(mod, aliases, node.value) == "sys.modules":
                return key
            if key == "__builtins__":
                return "builtins"
        if (
            isinstance(node, ast.Call)
            and node.args
            and (
                name(node.func) == "__import__"
                or self._referred(mod, aliases, node.func) == "importlib.import_module"
            )
        ):
            return _literal(node.args[0])
        return None

    def _namespace_child(self, parent, child, key):
        if not key:
            return
        if isinstance(parent, ast.Attribute) and parent.value is child:
            if _writes(parent):
                self.replacements.add((key, parent.attr))
            if parent.attr not in ("__dict__", "__setattr__", "__delattr__", "__getattribute__"):
                return
        if (
            key not in ("builtins", "types", "unittest.mock", "contextlib")
            and key not in self.r.modules
        ):
            return
        if (
            key != "builtins"
            and isinstance(parent, ast.Call)
            and name(parent.func) in ("getattr", "hasattr")
            and len(parent.args) > 1
        ):
            label = _literal(parent.args[1])
            if label and not label.startswith("__"):
                return
        self.exposed.add(key)

    def _namespace_use(self, mod, tree):
        # Reject escaping references to the actual builtin namespace even if
        # a write has no surface name (vars, a computed key, a helper call,
        # an alias or __dict__). Other modules affect only their own uses.
        aliases = dict(self.lens.imports.get(mod, {}))
        nodes = list(ast.walk(tree))
        for row in nodes:
            self._imports_at(aliases, row)
            self._terminals(mod, row)
        for parent in nodes:
            for child in ast.iter_child_nodes(parent):
                if isinstance(child, (ast.Name, ast.Attribute, ast.Subscript, ast.Call)):
                    self._namespace_child(parent, child, self._referred(mod, aliases, child))

    def _local_starts(self, unit, site, trail=()):
        yield unit.scope_id, site
        if unit.kind is ir.ScopeKind.MODULE or len(trail) >= 3 or unit.scope_id in trail:
            return
        for entry in self.r.incoming.get(unit.qualname, ()):
            if entry not in self.world.layout:
                continue
            owner, call = self.world.layout[entry]
            if (
                owner.module_qualname == unit.module_qualname
                and isinstance(call, ir.IRCallStmt)
                and entry not in owner.compiler_only_dispatch_ids
                and self.r.reader.safe(owner)
                and self.live(owner, call)
            ):
                yield from self._local_starts(owner, entry, (*trail, unit.scope_id))

    def in_order(self, caller, site, producer, registration):
        if caller is producer:
            return site > registration
        if caller.module_qualname == producer.module_qualname:
            starts = defaultdict(set)
            for uid, before in self._local_starts(producer, registration):
                starts[uid].add(before)
            return any(
                starts.get(uid) and min(starts[uid]) < after
                for uid, after in self._local_starts(caller, site)
            )
        if caller.kind is ir.ScopeKind.MODULE:
            if producer.kind is not ir.ScopeKind.MODULE:
                return False
            return any(
                symbol == ("MODULE", producer.module_qualname)
                for _, symbol in self._imports(caller, site)
            )
        return True

    def _factory(self, unit, expr):
        # These zero-argument standard library constructors return fresh objects.
        if not isinstance(expr, ast.Call) or expr.args or expr.keywords:
            return False
        if not isinstance(expr.func, ast.Name):
            return False
        sym = _qualified(self.lens, unit, expr.func)
        allowed = {
            "types.SimpleNamespace",
            "unittest.mock.Mock",
            "unittest.mock.MagicMock",
            "unittest.mock.AsyncMock",
            "unittest.mock.NonCallableMock",
        }
        if sym not in allowed or sym.partition(".")[0] in self.r.modules:
            return False
        path, _, attr = sym.rpartition(".")
        if path in self.exposed or (path, attr) in self.replacements:
            return False
        key = expr.func.id
        module = self.r.modules[unit.module_qualname]
        return key not in unit.local_vars | unit.cell_vars | unit.free_vars and isinstance(
            self.world.single(module, key), ir.IRImportStmt
        )

    def _unrelated(self, unit, st):
        # A write to obj.field.set is not a write to builtins.set when field was
        # just assigned a known fresh object on an ordinary local receiver.
        info = self.lens.defs.get(unit.qualname)
        require(info is not None, "builtin_owner")
        rows = info.node.body
        i = single(
            (
                j
                for j, s in enumerate(rows)
                if isinstance(s, ast.Assign)
                and len(s.targets) == 1
                and _span(s.targets[0]) == _span(st)
            ),
            "builtin_write",
        )
        require(
            i and isinstance(rows[i - 1], ast.Assign) and len(rows[i - 1].targets) == 1,
            "builtin_previous",
        )
        before, after = rows[i - 1], rows[i]
        require(
            self._factory(unit, before.value) and self._factory(unit, after.value), "fresh_object"
        )
        receiver = self.world.single(unit, st.base_var)
        require(isinstance(receiver, ir.IRLoadAttr), "nested_target")
        old = before.targets[0]
        require(
            isinstance(old, ast.Attribute)
            and old.attr == receiver.attr_name
            and name(old.value) == receiver.base_var,
            "fresh_location",
        )
        init = self.world.single(unit, receiver.base_var)
        require(isinstance(init, ir.IRCallStmt) and init.stmt_id < receiver.stmt_id, "owner_root")
        owner = self.world.symbol(
            unit.module_qualname, ast.Name(id=init.func_var), self.world.classes
        )
        require(owner and self.world.lineage_ok(owner), "owner_mro")
        module = self.r.modules[unit.module_qualname]
        require(
            init.func_var not in unit.local_vars | unit.cell_vars | unit.free_vars
            and self.r.reader.namespace(module, init.func_var) == ("CLASS", owner),
            "owner_binding",
        )
        labels = ("__getattribute__", "__getattr__", "__setattr__", "__new__", old.attr)
        require(all(not self.world.member(owner, k) for k in labels), "owner_access")
        require(not self.world.descriptor(owner, old.attr), "owner_descriptor")
        require(
            all(
                (cls, k) not in self.replacements for cls in self.world.order(owner) for k in labels
            ),
            "owner_mutation",
        )

    def primitive(self, unit, key):
        self.index()
        mod = unit.module_qualname
        require("builtins" not in self.exposed, "builtin_escape")
        require(mod not in self.exposed, "namespace_escape")
        require(self.r.reader.blocks.isdisjoint(((mod, "*"), (mod, key))), "builtin_block")
        require(self.impure.isdisjoint(((mod, key), ("*", key))), "primitive_mutation")
        if ("*", key) not in self.r.reader.blocks or key in self.safe_attributes:
            return
        stores = [
            (owner, st)
            for owner, st in self.external.get(key, ())
            if isinstance(st, ir.IRStoreAttr)
        ]
        require(0 < len(stores) <= 8, "wildcard_write")
        for owner, st in stores:
            self._unrelated(owner, st)
        self.safe_attributes.add(key)
        self.r.count["registry_separate_attribute"] += len(stores)

    def _save(self, module, unit, load, write):
        # Accept only restoring the exact saved copy in a context manager's
        # finally clause. No snapshot escapes, mutations or alternate stores.
        info = self.lens.defs.get(unit.qualname)
        require(info and isinstance(info.node, ast.FunctionDef), "restore_body")
        fn = info.node
        require(
            len(fn.decorator_list) == 1
            and _qualified(self.lens, unit, fn.decorator_list[0]) == "contextlib.contextmanager",
            "restore_decorator",
        )
        require(
            write.base_var == load.base_var and load.base_var in unit.global_vars,
            "restore_receiver",
        )
        owner = self.r.checked(self.r.modules[unit.module_qualname])
        actual = self.r.reader.namespace(owner, load.base_var)
        require(actual == ("MODULE", module.module_qualname), "restore_module")
        saved = write.value_var
        copy = self.world.single(unit, saved)
        require(
            isinstance(copy, ir.IRCallStmt)
            and copy.pos_args == ((load.target, False),)
            and load.stmt_id < copy.stmt_id < write.stmt_id,
            "save_call",
        )
        self.r.primitive(unit, copy, "set")
        require(
            sum(isinstance(n, ast.Name) and n.id == saved for n in ast.walk(fn)) == 2,
            "snapshot_escape",
        )
        assignment = single(
            (
                n
                for n in fn.body
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and name(n.targets[0]) == saved
            ),
            "save_assignment",
        )
        protected = single(
            (
                n
                for n in fn.body
                if isinstance(n, ast.Try)
                and any(
                    isinstance(f, ast.Assign)
                    and len(f.targets) == 1
                    and _span(f.targets[0]) == _span(write)
                    and name(f.value) == saved
                    for f in n.finalbody
                )
            ),
            "restore_finally",
        )
        require(
            assignment.end_lineno < protected.lineno and _span(assignment.value) == _span(copy),
            "restore_order",
        )
        definition = single(
            (
                s
                for s in owner.stmts
                if isinstance(s, ir.IRFuncDef) and s.child_scope_id == unit.scope_id
            ),
            "restore_definition",
        )
        return Restore(owner, unit, copy, write, definition.stmt_id)

    def restoration(self, module, root, key):
        self.index()
        require(key.startswith("_") and not key.endswith("__"), "public_registry")
        require(key not in self.strings, "reflective_access")
        external = self.external.get(key, ())
        if not external:
            return None
        require(root.func_var == "set" and len(external) == 2, "external_reference")
        (unit, load), (manager, write) = sorted(external, key=lambda pair: pair[1].stmt_id)
        require(
            unit is manager
            and isinstance(load, ir.IRLoadAttr)
            and isinstance(write, ir.IRStoreAttr),
            "external_mutation",
        )
        return self._save(module, unit, load, write)

    def _imports(self, module, before):
        rows = self.lens.modules[module.module_qualname].body
        direct = {_span(n) for n in rows if isinstance(n, (ast.Import, ast.ImportFrom))}
        for stmt in module.stmts:
            if stmt.stmt_id >= before or not isinstance(stmt, ir.IRImportStmt):
                continue
            if _span(stmt) not in direct:
                continue
            if self.world.single(module, stmt.target_var) is not stmt:
                continue
            identity = self.r.reader.namespace(module, stmt.target_var)
            if identity is not None:
                yield stmt, identity

    def _dependency(self, holder, producer):
        # The saving module imports a concrete class. Its declaration follows
        # the callback module import. Only exact, unambiguous imports qualify.
        expected = "MODULE", producer.module_qualname
        for st, identity in self._imports(holder.owner, holder.before):
            if identity == expected:
                return (Step(st.stmt_id, "import_before_save", producer.module_qualname),)
            if identity[0] != "CLASS":
                continue
            pair = self.world.definitions.get(identity[1])
            if not pair or pair[0].kind is not ir.ScopeKind.MODULE:
                continue
            origin, decl = pair
            if not self.r.reader.safe(origin):
                continue
            for link, bound in self._imports(origin, decl.stmt_id):
                if bound == expected:
                    return (
                        Step(link.stmt_id, "registration_import", producer.module_qualname),
                        Step(decl.stmt_id, "class_created", identity[1]),
                        Step(st.stmt_id, "import_before_save", identity[1]),
                    )
        return None

    def lifetime(self, holder, producer, stmt):
        require(not self.mutable_code, "function_mutation")
        if holder is None:
            return ()
        require(producer.kind is ir.ScopeKind.MODULE, "restore_lifetime")
        dep = self._dependency(holder, producer)
        require(
            dep
            and stmt.target
            and any(
                isinstance(s, ast.FunctionDef) and s.name == stmt.target
                for s in self.lens.modules[producer.module_qualname].body
            ),
            "restore_precedence",
        )
        return (
            *dep,
            Step(holder.save.stmt_id, "save", holder.save.func_var),
            Step(holder.restore.stmt_id, "restore", holder.restore.attr_name),
        )
