"""Dotted-path importer receipts for registered setting defaults.

An address reconstructs the imported singleton, default writer, accessor and resolver.
Application configuration, host entry and default survival are conditional.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31 import importstring_v31 as base
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_reaching_v31 import _dead


def one(items):
    seq = iter(items)
    first = next(seq, None)
    return first if next(seq, None) is None else None


def body(node):
    seq = node.body
    if (
        seq
        and isinstance(seq[0], ast.Expr)
        and isinstance(seq[0].value, ast.Constant)
        and type(seq[0].value.value) is str
    ):
        return seq[1:]
    return seq


def normal(op):
    return (
        isinstance(op, ir.IRCallStmt)
        and all(not star for _, star in op.pos_args)
        and all(k is not None for k, _ in op.kw_args)
    )


def simple(op, n):
    return normal(op) and len(op.pos_args) == n and not op.kw_args


class Importer(base.Scanner):
    def require(self, ok, reason):
        if not ok:
            self.reject(reason)

    def unique(self, u, kind, node):
        st = one(z for z in u.stmts if isinstance(z, kind) and _span(z) == _span(node))
        self.require(st, "ir_site")
        return st

    def field(self, unit, name, before):
        self.require(
            self.public(unit) and (unit.module_qualname, name) not in self.unstable,
            "unsigned_value",
        )
        st = self.defined(unit, name)
        self.require(
            st and (before is None or self.pos[st.stmt_id] < self.pos[before]), "not_reaching"
        )
        return st

    def verify_unpack(self, u, name, index, split):
        copy = self.field(u, name, None)
        self.require(isinstance(copy, ir.IRCopyVar), "split_copy")
        load = self.field(u, copy.source, copy.stmt_id)
        self.require(isinstance(load, ir.IRLoadSubscr), "split_item")
        key = self.field(u, load.index_var, load.stmt_id)
        seq = self.field(u, load.base_var, load.stmt_id)
        self.require(
            isinstance(key, ir.IRAssignConst)
            and type(key.lit_val) is int
            and key.lit_val == index
            and simple(seq, 1)
            and seq.func_var == "$opaque_unpack"
            and seq.pos_args[0][0] == split.target,
            "split_position",
        )
        return (
            base.Proof()
            .at(seq, "split-result", 2)
            .at(load, "split-position", index)
            .at(copy, "split-name", name)
        )

    def importer_body(self, u):
        fun = self.lens.defs[u.qualname].node
        self.require(isinstance(fun, ast.FunctionDef) and not fun.decorator_list, "import_decl")
        seq = body(fun)
        if len(seq) == 1 and isinstance(seq[0], ast.Try):
            branch = seq[0]
            self.require(
                not branch.orelse
                and not branch.finalbody
                and all(
                    len(h.body) == 1 and isinstance(h.body[0], ast.Raise) for h in branch.handlers
                ),
                "import_guard",
            )
            seq = branch.body
        self.require(
            len(seq) == 3
            and all(
                isinstance(st, ast.Assign)
                and len(st.targets) == 1
                and isinstance(st.value, ast.Call)
                for st in seq[:2]
            )
            and isinstance(seq[2], ast.Return)
            and isinstance(seq[2].value, ast.Call),
            "import_shape",
        )
        return seq

    def trace_importer(self, u):
        names = tuple(n for n in base.ids_of(u.param_sig) if n)
        self.require(len(names) == 1 and u.qualname in self.lens.defs, "import_param")
        arg = next(iter(names))
        first, second, last = self.importer_body(u)
        pair = first.targets[0]
        self.require(
            isinstance(pair, ast.Tuple)
            and len(pair.elts) == 2
            and all(isinstance(n, ast.Name) for n in pair.elts)
            and isinstance(second.targets[0], ast.Name),
            "import_names",
        )
        path, member = (n.id for n in pair.elts)
        module = second.targets[0].id
        self.require(
            len({path, member, module, arg}) == 4 and not self.written(u, arg), "import_collision"
        )
        split = self.unique(u, ir.IRCallStmt, first.value)
        self.require(simple(split, 2), "split_call")
        link = self.field(u, split.func_var, split.stmt_id)
        sep = self.field(u, split.pos_args[0][0], split.stmt_id)
        number = self.field(u, split.pos_args[1][0], split.stmt_id)
        self.require(
            isinstance(link, ir.IRLoadAttr)
            and link.base_var == arg
            and link.attr_name == "rsplit"
            and base.literal_text(sep) == "."
            and isinstance(number, ir.IRAssignConst)
            and type(number.lit_val) is int
            and number.lit_val == 1,
            "split_protocol",
        )
        proof = base.Proof().at(link, "path-partition", "rsplit").at(split, "last-dot", 1)
        proof = proof.join(
            self.verify_unpack(u, path, 0, split), self.verify_unpack(u, member, 1, split)
        )
        load = self.unique(u, ir.IRCallStmt, second.value)
        handler = self.direct.get(load.stmt_id)
        self.require(
            simple(load, 1)
            and load.target == module
            and load.pos_args[0][0] == path
            and handler
            and handler.kind == "import"
            and handler.data == base.MODULE_LOADER,
            "path_import",
        )
        select = self.unique(u, ir.IRCallStmt, last.value)
        helper = self.direct.get(select.stmt_id)
        self.require(
            helper
            and helper.kind == "builtin"
            and helper.data == "getattr"
            and simple(select, 2)
            and tuple(x for x, _ in select.pos_args) == (module, member),
            "path_member",
        )
        ret = one(self.returns[u.scope_id])
        self.require(
            ret
            and ret.value_var == select.target
            and self.field(u, module, select.stmt_id) is load
            and self.field(u, ret.value_var, ret.stmt_id) is select,
            "path_result",
        )
        return (
            proof.join(handler.p)
            .at(load, "path-import", handler.data, "module-resolution")
            .at(select, "path-member", member)
            .at(ret, "path-return", u.qualname)
        )


class Writer(Importer):
    def known_false(self, node, known):
        if isinstance(node, ast.BoolOp):
            values = tuple(self.known_false(n, known) for n in node.values)
            return any(values) if isinstance(node.op, ast.And) else all(values)
        return any(base.test_bool(node, k, v) is False for k, v in known.items())

    def guard(self, frame, u, op, selector, path, seq):
        fn = frame.u
        known = {"name": selector, "default": (path,) if seq else path}
        for param in known:
            value = frame.values.get(param)
            self.require(
                value
                and value.kind == "ref"
                and value.data.frame.u is u
                and value.data.raw == dict(op.kw_args)[param],
                "registration_formal",
            )
        p = base.Proof()
        for param, v in frame.values.items():
            if param in known or v.kind != "ref" or self.written(fn, param):
                continue
            source = self.defined(v.data.frame.u, v.data.raw)
            if isinstance(source, ir.IRAssignConst) and type(source.lit_val) in (bool, type(None)):
                known[param] = source.lit_val
                p = p.at(source, "registration-flag", param + "=" + str(source.lit_val))
        for test in body(self.lens.defs[fn.qualname].node)[:-1]:
            if not any(isinstance(n, (ast.Return, ast.Raise)) for n in ast.walk(test)):
                continue
            jump = one(j for n, j in self.conditions(fn) if n is test)
            self.require(jump and self.known_false(test.test, known), "registration_control")
            p = p.at(jump, "registration-guard", "continue")
        return p

    def interference(self, owner, entry):
        table = entry.base_var
        refs = {(owner.module_qualname, table): owner}
        for home, decl in self.imports.get(table, ()):
            if decl.module_qualname == owner.module_qualname:
                refs[home.module_qualname, decl.target_var] = home
        for unit in self.known.values():
            if unit.module_qualname not in {q for q, n in refs}:
                continue
            for op in unit.stmts:
                if not isinstance(op, (ir.IRStoreSubscr, ir.IRLoadAttr)):
                    continue
                named = refs.get((unit.module_qualname, op.base_var))
                if not named or self.origin(unit, op.base_var) is not named:
                    continue
                if isinstance(op, ir.IRStoreSubscr):
                    self.require(op is entry, "competing_entry")
                elif op.attr_name in (
                    "update",
                    "clear",
                    "pop",
                    "popitem",
                    "__setitem__",
                    "setdefault",
                    "__delitem__",
                ):
                    self.reject("registry_change")

    def literal(self, u, raw, at):
        return base.literal_text(self.field(u, raw, at.stmt_id))

    def record_kind(self, u, op, selector):
        key = self.field(u, dict(op.kw_args)["name"], op.stmt_id)
        self.require(base.literal_text(key) == selector, "registration_name")
        st = self.field(u, dict(op.kw_args)["default"], op.stmt_id)
        seq = isinstance(st, ir.IRAllocObj)
        if seq:
            self.require(
                st.alloc_kind in ("tuple", "list") and len(st.elem_vars) == 1, "default_sequence"
            )
            element = self.field(u, st.elem_vars[0], st.stmt_id)
        else:
            element = st
        path = base.literal_text(element)
        self.require(
            path
            and ":" not in path
            and base.QUALIFIED.fullmatch(path)
            and element.stmt_id in self.roots,
            "default_path",
        )
        p = base.Proof().at(key, "setting-name", selector).at(element, "literal", path)
        if seq:
            p = p.at(st, "setting-sequence", st.alloc_kind)
        return path, seq, p

    def registrar(self, u, op, selector):
        self.require(
            normal(op)
            and self.call(u, op)
            in [
                st.value
                for st in self.lens.modules[u.module_qualname].body
                if isinstance(st, ast.Expr)
            ],
            "registration_scope",
        )
        handler = self.direct.get(op.stmt_id)
        self.require(handler and handler.kind == "function", "registration_function")
        frame = self.invoke(self.template(u), op, handler)
        fn = frame.u
        owner = self.parent_unit(fn)
        self.require(
            fn.qualname in self.lens.defs
            and owner
            and owner.kind is ir.ScopeKind.MODULE
            and not self.written(fn, "name")
            and not self.written(fn, "default"),
            "registration_arguments",
        )
        path, seq, p = self.record_kind(u, op, selector)
        p = p.join(self.guard(frame, u, op, selector, path, seq))
        entry = one(
            st for st in fn.stmts if isinstance(st, ir.IRStoreSubscr) and st.index_var == "name"
        )
        self.require(entry and self.origin(fn, entry.base_var) is owner, "registration_store")
        record = self.field(fn, entry.value_var, entry.stmt_id)
        self.require(
            isinstance(record, ir.IRAllocObj)
            and record.alloc_kind == "dict"
            and len(record.key_vars) == len(record.elem_vars),
            "registration_record",
        )
        labels = tuple(self.literal(fn, var, record) for var in record.key_vars)
        self.require(
            all(labels)
            and len(labels) == len(set(labels))
            and dict(zip(labels, record.elem_vars, strict=True)).get("default") == "default",
            "registration_payload",
        )
        self.interference(owner, entry)
        table = self.field(owner, entry.base_var, None)
        self.require(
            isinstance(table, ir.IRAllocObj)
            and table.alloc_kind == "dict"
            and not table.elem_vars
            and not table.key_vars,
            "registration_table",
        )
        rhs = body(self.lens.defs[fn.qualname].node)[-1]
        self.require(
            isinstance(rhs, ast.Assign)
            and len(rhs.targets) == 1
            and _span(rhs.targets[0]) == _span(entry),
            "registration_tail",
        )
        proof = (
            p.join(frame.p)
            .at(op, "setting-registration", fn.qualname, "registration-execution")
            .at(table, "registry-records", owner.qualname + "." + entry.base_var)
            .at(record, "setting-default", "default")
            .at(entry, "store-setting", selector, "mutable-table")
        )
        return (
            owner,
            entry.base_var,
            path,
            seq,
            proof,
            (frame, record, dict(zip(labels, record.elem_vars, strict=True))),
        )

    def mapping(self):
        out = defaultdict(list)
        for u, op in self.calls:
            if u.kind is not ir.ScopeKind.MODULE or not normal(op):
                continue
            kw = dict(op.kw_args)
            if not {"default", "name"} <= set(kw):
                continue
            name = base.literal_text(self.defined(u, kw["name"]))
            if not name or not name.isidentifier():
                continue
            out[name].append((u, op))
        return out

    def settings_import(self, u, st):
        name = st.base_var
        where = self.origin(u, name)
        self.require(
            where and where.kind in (ir.ScopeKind.MODULE, ir.ScopeKind.FUNCTION), "settings_scope"
        )
        src = self.field(where, name, st.stmt_id if u is where else None)
        self.require(
            isinstance(src, ir.IRImportStmt)
            and not src.relative_level
            and src.imported_symbol
            and src.module_qualname,
            "settings_import",
        )
        module = self.names.get(base.norm(src.module_qualname))
        self.require(self.public(module) and module.kind is ir.ScopeKind.MODULE, "settings_origin")
        obj = self.field(module, src.imported_symbol, None)
        self.require(simple(obj, 0), "settings_factory")
        ref = self.direct.get(obj.stmt_id)
        self.require(ref and ref.kind == "class", "settings_class")
        cls = self.native(ref.data)
        self.require(cls and self.parent_unit(cls) is module, "settings_singleton")
        decl = self.lens.classes[ref.data]
        self.require(
            not (
                decl.bases
                or decl.keywords
                or decl.decorator_list
                or set(self.w.index.writes.get(ref.data, ())).intersection(
                    {st.attr_name, "__getattribute__", "__init__", "__new__"}
                )
            ),
            "lookup_override",
        )
        proof = ref.p.at(obj, "settings-allocation", cls.qualname, "construction").at(
            src, "settings-import", module.qualname + "." + src.imported_symbol
        )
        return module, cls, proof

    def selector(self, u, op):
        self.require(simple(op, 1), "dotted_input")
        st = self.field(u, op.pos_args[0][0], op.stmt_id)
        proof = base.Proof()
        if isinstance(st, ir.IRCopyVar):
            proof = proof.at(st, "setting-alias", st.target)
            st = self.field(u, st.source, st.stmt_id)
        is_loop = isinstance(st, base.ir_ops.IRUnaryOp)
        if is_loop:
            self.require(st.op.value == "iter_next", "collection_element")
            start = self.field(u, st.operand_var, st.stmt_id)
            self.require(
                isinstance(start, base.ir_ops.IRUnaryOp) and start.op.value == "iter_init",
                "setting_iterator",
            )
            proof = proof.at(start, "iterate-setting", "list", "iteration").at(
                st, "setting-element", 0
            )
            st = self.field(u, start.operand_var, start.stmt_id)
        self.require(
            isinstance(st, ir.IRLoadAttr) and st.attr_name.isidentifier(), "setting_operand"
        )
        return st, is_loop, proof.at(st, "setting-read", st.attr_name, "setting-selected")


class Accessor(Writer):
    def flag(self, registration, field):
        frame, record, attrs = registration
        var = attrs.get(field)
        val = frame.values.get(var)
        self.require(val and val.kind == "ref", "guard_field")
        constant = self.field(val.data.frame.u, val.data.raw, val.data.before)
        self.require(
            isinstance(constant, ir.IRAssignConst) and constant.lit_val is False, "active_overlay"
        )
        source = base.Proof().at(constant, "registration-switch", field + "=False")
        for write in self.written(frame.u, var, record.stmt_id):
            self.require(
                isinstance(write, ir.IRAssignConst) and write.lit_val is False, "changed_switch"
            )
            source = source.at(write, "registration-switch", field + "=False")
        return source

    def load_record(self, get, owner, table, param, stmt):
        self.require(
            isinstance(stmt, ast.Try)
            and not (stmt.finalbody or stmt.orelse)
            and len(stmt.body) == 1
            and len(stmt.handlers) == 1,
            "access_try",
        )
        row = stmt.body[0]
        self.require(
            isinstance(row, ast.Assign)
            and len(row.targets) == 1
            and isinstance(row.targets[0], ast.Name),
            "access_row",
        )
        entry = self.unique(get, ir.IRLoadSubscr, row.value)
        self.require(
            entry.target == row.targets[0].id
            and entry.index_var == param
            and entry.base_var == table
            and self.origin(get, table) is owner
            and self.defined(get, entry.target) is entry,
            "access_registry",
        )
        return entry

    def permitted_branch(self, get, registration, entry, branch):
        jump = one(j for n, j in self.conditions(get) if n is branch)
        self.require(jump, "unknown_selector")
        field = self.field(get, jump.cond_var, jump.stmt_id)
        self.require(
            isinstance(field, ir.IRLoadSubscr)
            and field.base_var == entry.target
            and _span(field) == _span(branch.test),
            "selector_field",
        )
        label = self.literal(get, field.index_var, field)
        return (
            self.flag(registration, label)
            .at(field, "settings-switch", label)
            .at(jump, "settings-branch", "fallback")
        )

    def fallback(self, get, owner, table, param, p, registration, seq):
        self.require(
            len(seq) in (2, 3)
            and isinstance(seq[-1], ast.Return)
            and isinstance(seq[-1].value, ast.Call),
            "fallback_body",
        )
        entry = self.load_record(get, owner, table, param, seq[0])
        p = p.at(entry, "access-record", table)
        if len(seq) == 3:
            p = p.join(self.permitted_branch(get, registration, entry, seq[1]))
        op = self.unique(get, ir.IRCallStmt, seq[-1].value)
        caller = self.direct.get(op.stmt_id)
        self.require(
            simple(op, 3)
            and caller
            and caller.kind == "builtin"
            and caller.data == "getattr"
            and op.pos_args[1][0] == param,
            "fallback_getattr",
        )
        proxy = self.lexical(get, op.pos_args[0][0], op.stmt_id)
        self.require(
            proxy and proxy.kind == "import" and proxy.data == "django.conf.settings",
            "fallback_settings",
        )
        value = self.field(get, op.pos_args[2][0], op.stmt_id)
        self.require(
            isinstance(value, ir.IRLoadSubscr)
            and value.base_var == entry.target
            and self.literal(get, value.index_var, value) == "default",
            "fallback_slot",
        )
        ret = self.unique(get, ir.IRReturnStmt, seq[-1])
        self.require(
            ret.value_var == op.target and self.field(get, ret.value_var, ret.stmt_id) is op,
            "fallback_return",
        )
        return (
            p.join(proxy.p)
            .at(value, "access-default", "default", "default-selected")
            .at(op, "settings-override", proxy.data, "override-absent")
            .at(ret, "access-return", get.qualname)
        )

    def direct_path(self, get, owner, table, param, p):
        seq = body(self.lens.defs[get.qualname].node)
        self.require(
            len(seq) == 1
            and isinstance(seq[0], ast.Return)
            and isinstance(seq[0].value, ast.Subscript),
            "access_shape",
        )
        ret = one(self.returns[get.scope_id])
        self.require(ret, "access_return")
        value = self.field(get, ret.value_var, ret.stmt_id)
        self.require(
            isinstance(value, ir.IRLoadSubscr)
            and self.literal(get, value.index_var, value) == "default",
            "access_slot",
        )
        item = self.field(get, value.base_var, value.stmt_id)
        self.require(
            isinstance(item, ir.IRLoadSubscr)
            and item.base_var == table
            and item.index_var == param
            and self.origin(get, table) is owner,
            "access_table",
        )
        return (
            p.at(item, "access-record", table)
            .at(value, "access-default", "default", "default-selected")
            .at(ret, "access-return", get.qualname)
        )

    def shadowing(self, cls, owner, singleton, label):
        blocked = {label, "__getattribute__", "__getattr__", "__class__"}
        for field in blocked:
            for u, store in self.attrs.get(field, ()):
                source = self.lexical(u, store.base_var, store.stmt_id)
                if source and source.kind == "import" and source.data == "django.conf.settings":
                    return True
                if self.owner(u) == cls.qualname and store.base_var == base.first(u):
                    return True
                if self.origin(u, store.base_var) is owner and store.base_var in (
                    singleton,
                    base.key(cls.qualname),
                ):
                    return True
                home = self.origin(u, store.base_var)
                src = self.defined(home, store.base_var) if home else None
                if (
                    isinstance(src, ir.IRImportStmt)
                    and src.module_qualname == owner.module_qualname
                    and src.imported_symbol == singleton
                ):
                    return True
        return False

    def access(self, cls, owner, table, st, registration):
        unit = self.w.layout[st.stmt_id][0]
        imp = self.defined(self.origin(unit, st.base_var), st.base_var)
        self.require(
            not self.shadowing(cls, owner, imp.imported_symbol, st.attr_name), "settings_write"
        )
        get = self.method(cls.qualname, "__getattr__")
        self.require(get and get.qualname in self.lens.defs, "access_decl")
        params = tuple(k for k in base.ids_of(get.param_sig) if k)
        self.require(
            len(params) == 2 and all(not self.written(get, k) for k in params), "access_parameters"
        )
        arg = base.Value("literal", st.attr_name)
        recv = base.Value("self", cls.qualname)
        p = base.Proof().at(
            self.defs[get.scope_id], "settings-access", get.qualname, "attribute-fallback"
        )
        frame = self.complete(get, base.Packet((arg,)), p, st, "read-bind", recv)
        seq = body(self.lens.defs[get.qualname].node)
        if seq and isinstance(seq[0], ast.Try):
            return self.fallback(get, owner, table, params[-1], frame.p, registration, seq)
        return self.direct_path(get, owner, table, params[-1], frame.p)


class Scanner(Accessor):
    """Construct finite offers for a physically registered loader default."""

    def stable(self, target):
        # Reject visible monkey patches of the exported object or real constructor.
        q = target.qualname
        parent = self.parent_unit(target)
        mod = parent.qualname
        label = base.key(q)
        owners = set(self.w.order(q) or ()) if target.kind is ir.ScopeKind.CLASS else set()
        attrs = {"__init__", "__new__", "__bases__", "__class__"}

        def written(unit, raw, sid, field):
            sender = self.lexical(unit, raw, sid)
            if not sender:
                return False
            if sender.kind == "module" and sender.data == mod and field in (None, label):
                return True
            return (
                sender.kind == "class"
                and sender.data in owners
                and (field is None or field in attrs)
            )

        for field in attrs | {label}:
            if any(
                written(u, op.base_var, op.stmt_id, field) for u, op in self.attrs.get(field, ())
            ):
                return False
        for u, op in self.calls:
            if op.func_var not in ("setattr", "delattr") or len(op.pos_args) < 2:
                continue
            field = base.literal_text(self.defined(u, op.pos_args[1][0]))
            if written(u, op.pos_args[0][0], op.stmt_id, field):
                return False
        return True

    def __init__(self, w):
        self.stats = Counter()
        self._rows = ()
        self.dead = {}
        self.importers = {}
        if not any(
            isinstance(st, ir.IRImportStmt) and st.module_qualname == "importlib"
            for unit in w.units.values()
            for st in unit.stmts
        ):
            return
        super().__init__(w)
        if not self.roots:
            return
        self.registrations = self.mapping()
        candidates = {p.u.qualname for p in self.pivots if p.handler.data == base.MODULE_LOADER}
        self.pivots = []
        for q in sorted(candidates):
            try:
                u = self.native(q)
                if not u or u.kind is not ir.ScopeKind.FUNCTION:
                    continue
                self.importers[q] = self.trace_importer(u)
                self.pivots.extend(self.incoming[q])
            except base.Refusal:
                continue
        self.stats["qualified_readers"] = len(self.importers)
        self.stats["dispatch_inputs"] = len(self.pivots)

    def dispatch(self, f, pivot):
        u, op, handler = pivot
        st, loop, receipt = self.selector(u, op)
        registration = one(self.registrations.get(st.attr_name, ()))
        self.require(registration, "ambiguous_setting")
        module, table, path, seq, origin, spec = self.registrar(*registration, st.attr_name)
        self.require(loop == seq, "collection_mismatch")
        owner, cls, obj = self.settings_import(u, st)
        self.require(owner is module, "different_registry")
        getter = self.access(cls, owner, table, st, spec)
        target = self.qualified(path)
        self.require(target and self.stable(target), "changed_provider")
        frame = self.invoke(f, op, handler)
        proof = origin.join(obj, getter, receipt, frame.p, self.importers[handler.data]).at(
            op, "loader", handler.data, "positive-path"
        )
        yield from self.root(f, op, handler.data, base.Value("literal", path), proof)

    def legal(self, step):
        pair = self.w.layout.get(step.site)
        if not pair:
            return False
        u, st = pair
        mod = u.module_qualname
        if (
            not self.public(u)
            or st.span.file_path != u.file_path
            or st.stmt_id in u.compiler_only_dispatch_ids
        ):
            return False
        if mod not in self.dead:
            self.dead[mod] = tuple(_span(n) for n in _dead(self.lens.modules[mod]))
        pos = _span(st)[:2]
        return not any(a[:2] <= pos < a[2:] for a in self.dead[mod])

    def record(self, f, op, target, p):
        self.require(
            normal(op)
            and not set(p.gaps).intersection(
                {"existential-arguments", "unknown-unpack", "empty-unpack", "external-packet"}
            ),
            "setting_shape",
        )
        self.require(all(self.legal(st) for st in p.path), "setting_origin")
        ops = {st.operation for st in p.path}
        self.require(
            not ops.intersection({"forward-keywords", "forward-positional", "selected-store"})
            and {
                "bind",
                "store-setting",
                "setting-read",
                "setting-default",
                "access-default",
                "path-return",
                "resolve-string",
            }
            <= ops,
            "setting_incomplete",
        )
        support = tuple(
            st.site for st in p.path if st.operation == "literal" and st.site in self.roots
        )
        self.require(len(support) == 1, "setting_root")
        steps = p.path
        if len(steps) > self.limits.path:
            selected = tuple(
                st
                for st in steps
                if st.operation
                not in (
                    "formal-default",
                    "entry-shape",
                    "formal",
                    "import",
                    "shape",
                    "alias",
                    "copy",
                    "split-name",
                    "split-position",
                    "declaration",
                )
            )
            self.require(selected and len(selected) + 1 <= self.limits.path, "path_limit")
            steps = (
                *selected[:-1],
                Step("full-path", steps[0].site, base.checksum(self.w, steps)),
                selected[-1],
            )
        row = Candidate(
            f.u.qualname,
            target.qualname,
            _span(op),
            op.stmt_id,
            "preference.default",
            "structural",
            steps,
            p.gaps,
        )
        self.support[row] = support
        self.full[row] = p.path

    def request_packets(self, *args):
        self.stats["setting_shape"] += 1
