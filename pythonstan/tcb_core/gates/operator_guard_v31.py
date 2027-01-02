"""Class structure and non-escaping initializer for positive operator queries."""
from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.operator_support_v31 import local, pristine, symbol
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.gates.registry_guard_v31 import Refused, name, require, single
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_protocol_v31 import _pristine
from pythonstan.tcb_core.gates.witness_registry_v31 import body

_SPECIAL = frozenset(("__new__", "__getattribute__", "__init__", "__bases__"))
_LAYOUT = frozenset(("__dict__", "__class__", "__slots__", "__weakref__"))


def literal(x):
    return x.value if isinstance(x, ast.Constant) and type(x.value) is str else None


def pure(x):
    if isinstance(x, ast.Constant):
        return True
    if isinstance(x, ast.Lambda):
        return not x.args.defaults and not any(x.args.kw_defaults)
    if isinstance(x, ast.UnaryOp):
        return isinstance(x.op, (ast.UAdd, ast.USub)) and isinstance(x.operand, ast.Constant) and type(
            x.operand.value) in (int, float)
    if isinstance(x, (ast.List, ast.Tuple)):
        return all(pure(y) for y in x.elts)
    if isinstance(x, ast.Dict):
        return all(isinstance(k, ast.Constant) for k in x.keys) and all(pure(y) for y in x.values)
    return False


def builtin(index, u, k):
    require(_pristine(index.w, u, k) and index.reader.builtin(u, k), "builtin")


def scope(index, unit):
    require(unit.module_qualname not in index.w.tainted and unit.scope_id not in index.ev.visited,
            "polluted")
    require(not unit.is_comprehension and unit.eager_call_owner is None, "inlined")
    index.reader.scope(unit)


def method(index, owner, label, *, declaration_only=False):
    w = index.w
    member = w.member(owner.qualname, label)
    require(member and not member.guarded and member.binding == "method", "ordinary_method")
    u = member.scope
    if declaration_only:
        # A dispatch destination contributes its signed function and signature.
        # Read no formal, result, frame or slot of the destination body.
        require(u.module_qualname not in w.tainted, "polluted")
        index.reader.definition(u)
    else:
        scope(index, u)
    require(u.parent_scope_id == owner.scope_id and not u.free_vars, "lexical_owner")
    decl = w.single(owner, label)
    require(isinstance(decl, ir.IRFuncDef) and decl.child_scope_id == u.scope_id, "member_identity")
    rec = w.lens.defs.get(u.qualname)
    require(rec and isinstance(rec.node, ast.FunctionDef) and not rec.node.decorator_list, "method_kind")
    require(not any(isinstance(x, (ast.Yield, ast.YieldFrom)) for x in ast.walk(rec.node)), "generator")
    symbol(index.reader, owner, label, "FUNCTION", u.qualname)
    return member, rec.node


def _primitive_type(index, fn, node):
    """An exact active builtin call is stronger than an unrelated homonymous field store."""
    rr, w = index.reader, index.w
    require(_pristine(w, fn, "type") and "builtins" not in w.lens.modules, "type_shadow")
    site = index.statement(fn, node, ir.IRCallStmt)
    require(site.func_var == "type" and not site.kw_args and
            len(site.pos_args) == 3 and arguments(site), "type_form")
    item = rr.actual(fn, site.stmt_id)
    src = rr.cell(ids.make_call_target_slot_desc(site.stmt_id))
    dst = rr.cell(ids.make_anchor_slot_desc(site.stmt_id))
    require(src.slot == item.src and dst.slot == item.dst and not src.opened, "type_anchor")
    require(len(item.pos) == 3 and not item.kw and not any(star for _, star in item.pos), "type_arity")
    for slot, _ in item.pos:
        rr.read(slot)
    token = single(src.positives, "type_builtin")
    require(rr.atom(token)[:2] == ("BUILTIN_FUNC", "builtins.type"), "type_primitive")
    if not hasattr(index, "_type_guard"):
        # Direct aliasing or dynamic namespace replacement can invalidate
        # lexical builtins even with a currently precise implementation slot.
        homes = set()
        for unit in w.units.values():
            marks = {"builtins", "__builtins__", "__import__"}
            if marks & (unit.local_vars | unit.free_vars | unit.global_vars):
                homes.add(unit.module_qualname)
            index.count["operator_namespace_ir"] += len(unit.stmts)
            for st in unit.stmts:
                if (isinstance(st, ir.IRStoreAttr) and st.attr_name == "type") or (
                        isinstance(st, ir.IRImportStmt) and st.module_qualname == "builtins"):
                    homes.add(unit.module_qualname)
        for mod in sorted(homes):
            root = w.lens.modules.get(mod)
            require(root, "unsigned_namespace")
            imports = w.lens.imports.get(mod, {})
            aliases_ = {k for k, v in imports.items() if v == "builtins"} | {"builtins", "__builtins__"}
            for n in ast.walk(root):
                index.count["operator_namespace_rows"] += 1
                if isinstance(n, ast.Import):
                    aliases_.update(a.asname or a.name for a in n.names if a.name == "builtins")
                if isinstance(n, ast.Assign) and name(n.value) in aliases_:
                    aliases_.update(name(t) for t in n.targets if name(t))
                if isinstance(n, ast.Name) and n.id == "__builtins__" and _written(n):
                    raise Refused("builtin_namespace")
                if isinstance(n, ast.Attribute) and _written(n) and n.attr == "type":
                    require(isinstance(n.value, ast.Name) and name(n.value) not in aliases_, "builtin_write")
                if isinstance(n, ast.Subscript) and _written(n):
                    require(name(n.value) not in aliases_ or literal(n.slice) not in (None, "type"),
                            "builtin_namespace")
                if isinstance(n, ast.Call) and name(n.func) in ("setattr", "delattr") and n.args:
                    if name(n.args[0]) in aliases_:
                        require(len(n.args) > 1 and literal(n.args[1]) not in (None, "type"), "builtin_setattr")
        index._type_guard = True


def _descriptor_builder(index, home, expr):
    """A narrowly delimited read-only descriptor decorator.

    The only constructed type is an ordinary builtin string subclass.
    Its two hooks construct the descriptor and read it, never __set_name__.
    The constructor may assign only a fresh string-subclass field.
    """
    require(isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and not expr.keywords,
            "decorator")
    w = index.w
    q = home.qualname + "." + expr.func.id
    rec = w.lens.defs.get(q)
    require(rec and isinstance(rec.node, ast.FunctionDef) and not rec.node.decorator_list, "builder")
    fn = rec.node
    scope_unit = single(w.keys.get(q, ()), "builder_identity")
    scope(index, scope_unit)
    symbol(index.reader, home, expr.func.id, "FUNCTION", q)
    require(isinstance(w.single(home, expr.func.id), ir.IRFuncDef), "builder_definition")
    builtin(index, scope_unit, "str")
    require(not fn.args.posonlyargs and not fn.args.kwonlyargs and not fn.args.vararg and not fn.args.kwarg,
            "builder_signature")
    require(len(fn.args.args) == len(expr.args) and len(expr.args) == 3 and not fn.args.defaults, "builder_arity")
    actual = {n.arg: v for n, v in zip(fn.args.args, expr.args)}
    require(literal(expr.args[0]) and name(expr.args[1]) == "str" and
            (name(expr.args[2]) in ("__name__", "__module__", "__doc__") or pure(expr.args[2])),
            "builder_args")
    rows = body(fn)
    require(len(rows) == 3 and isinstance(rows[-1], ast.Return), "builder_body")
    hooks = {n.name: n for n in rows[:-1] if isinstance(n, ast.FunctionDef)}
    require(set(hooks) == {"__new__", "__get__"} and not any(x.decorator_list for x in hooks.values()),
            "descriptor_hooks")
    get = rows[-1].value
    require(isinstance(get, ast.Call) and name(get.func) == "type" and len(get.args) == 3 and not get.keywords,
            "builder_type")
    _primitive_type(index, scope_unit, get)
    label, parents, namespace = get.args
    require(actual.get(name(label)) is expr.args[0] and isinstance(parents, ast.Tuple) and
            len(parents.elts) == 1 and actual.get(name(parents.elts[0])) is expr.args[1], "descriptor_base")
    require(isinstance(namespace, ast.Dict) and len(namespace.keys) == 2 and
            {literal(k): name(v) for k, v in zip(namespace.keys, namespace.values)} ==
            {k: k for k in hooks}, "descriptor_namespace")
    ctor = hooks["__new__"]
    require(len(ctor.args.args) == 2 and len(body(ctor)) == 3 and
            not ctor.args.posonlyargs and not ctor.args.kwonlyargs and not ctor.args.defaults and
            not ctor.args.vararg and not ctor.args.kwarg, "descriptor_ctor")
    for hook in hooks.values():
        require(not hook.returns and all(not arg.annotation for arg in
                (*hook.args.posonlyargs, *hook.args.args, *hook.args.kwonlyargs)) and
                all(x is None or pure(x) for x in (*hook.args.defaults, *hook.args.kw_defaults)),
                "descriptor_annotations")
    cls, arg = (x.arg for x in ctor.args.args)
    one, two, ret = body(ctor)
    require(isinstance(one, ast.Assign) and len(one.targets) == 1 and name(one.targets[0]) and
            isinstance(two, ast.Assign) and len(two.targets) == 1 and
            isinstance(ret, ast.Return) and name(ret.value) == name(one.targets[0]), "descriptor_value")
    target, call = two.targets[0], one.value
    require(isinstance(target, ast.Attribute) and name(target.value) == name(ret.value) and
            target.attr not in _LAYOUT and name(two.value) == arg, "descriptor_write")
    require(isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and call.func.attr == "__new__"
            and actual.get(name(call.func.value)) is expr.args[1] and not call.keywords and
            len(call.args) == 2 and name(call.args[0]) == cls and actual.get(name(call.args[1])) is expr.args[2],
            "descriptor_primitive")


def _mangle(owner, label):
    """Class compilation mangles private identifiers, never setattr strings."""
    cls = owner.rpartition(".")[2].lstrip("_")
    if cls and label.startswith("__") and not label.endswith("__") and "." not in label:
        return "_" + cls + label
    return label


def namespace(index, owner, home):
    w = index.w
    q = owner.qualname
    node = w.lens.classes[q]
    require(w.lineage_ok(q) and not node.bases and not node.keywords and not node.decorator_list, "lineage")
    require(not getattr(node, "type_params", ()), "generic")
    require(not (w.index.writes.get(q, set()) & {"__new__", "__getattribute__", "__del__", "__bases__"}),
            "interceptor")
    storage = None
    for row in body(node):
        if isinstance(row, ast.Pass):
            continue
        if isinstance(row, ast.Assign) and len(row.targets) == 1 and name(row.targets[0]):
            if isinstance(row.value, ast.Name):
                # Class-body aliases of an earlier ordinary declaration carry
                # identity only when both signed cells still agree.
                left, right = name(row.targets[0]), row.value.id
                source, copy = w.single(owner, right), w.single(owner, left)
                require(isinstance(source, ir.IRFuncDef) and not source.decorator_vars and
                        isinstance(copy, ir.IRCopyVar) and copy.source == right and
                        source.stmt_id < copy.stmt_id, "class_alias_definition")
                qualified = q + "." + right
                require(symbol(index.reader, owner, left, "FUNCTION", qualified) ==
                        symbol(index.reader, owner, right, "FUNCTION", qualified), "class_alias_binding")
                continue
            require(pure(row.value), "class_value")
            if name(row.targets[0]) == "__slots__":
                require(isinstance(row.value, (ast.Tuple, ast.List)) and
                        all(literal(n) and literal(n).isidentifier() for n in row.value.elts), "class_slots")
                require(storage is None and w.single(owner, "__slots__") is not None, "duplicate_slots")
                names = [_mangle(q, literal(n)) for n in row.value.elts]
                reserved = {"__dict__", "__weakref__"}
                declared = {_mangle(q, n) for n in w.index.writes.get(q, ())}
                require(len(set(names)) == len(names) and
                        not ((set(names) - reserved) & (declared | _SPECIAL | {"__class__"})), "slot_collision")
                storage = frozenset(names)
            continue
        require(isinstance(row, ast.FunctionDef) and len(row.decorator_list) <= 1, "class_body")
        require(all(x is None or pure(x) for x in (*row.args.defaults, *row.args.kw_defaults)),
                "class_defaults")
        if not row.decorator_list:
            continue
        dec = row.decorator_list[0]
        if name(dec) in ("classmethod", "staticmethod", "property"):
            builtin(index, owner, name(dec))
        else:
            builtin(index, owner, "str")
            _descriptor_builder(index, home, dec)
    return storage


def _written(n):
    return isinstance(getattr(n, "ctx", None), (ast.Store, ast.Del))


def aliases(index, mod, q):
    key = mod, q
    if key in index.aliases:
        return index.aliases[key]
    names = {n for n, address in index.w.lens.imports.get(mod, {}).items() if address == q}
    if mod == q.rpartition(".")[0]:
        names.add(q.rpartition(".")[2])
    writes = set()
    for n in index.nodes(mod):
        if isinstance(n, ast.Global):
            writes.update(n.names)
        if isinstance(n, ast.Name) and n.id in ("globals", "locals", "vars", "__builtins__"):
            writes.add("*")
        if isinstance(n, (ast.Assign, ast.NamedExpr, ast.AnnAssign)):
            if name(n.value) in ("setattr", "delattr", "getattr") or (
                    isinstance(n.value, ast.Attribute) and n.value.attr in ("__setattr__", "__delattr__")):
                writes.add("*")
        if isinstance(n, ast.Assign) and name(n.value) in names:
            names.update(name(t) for t in n.targets if name(t))
        if isinstance(n, ast.Attribute) and _written(n):
            if name(n.value) in names or isinstance(n.value, ast.Call) and name(n.value.func) == "type":
                writes.add(n.attr)
            if n.attr in ("__code__", "__defaults__", "__kwdefaults__"):
                writes.add("*")
        elif isinstance(n, ast.Call):
            if name(n.func) in ("exec", "eval"):
                writes.add("*")
            if isinstance(n.func, ast.Call) and name(n.func.func) == "getattr":
                writes.add("*")
            if (name(n.func) == "getattr" or isinstance(n.func, ast.Attribute) and
                    n.func.attr == "__getattribute__") and any(
                    literal(x) in ("__setattr__", "__delattr__") for x in n.args):
                writes.add("*")
            if name(n.func) in ("setattr", "delattr") or (
                    isinstance(n.func, ast.Attribute) and n.func.attr in ("__setattr__", "__delattr__")):
                if len(n.args) >= 2 and literal(n.args[1]):
                    writes.add(literal(n.args[1]))
                if n.args and (name(n.args[0]) in names or
                               isinstance(n.args[0], ast.Call) and name(n.args[0].func) == "type"):
                    writes.add(literal(n.args[1]) or "*" if len(n.args) > 1 else "*")
        elif isinstance(n, ast.Subscript) and _written(n):
            if isinstance(n.value, ast.Call) and name(n.value.func) in ("globals", "vars", "locals"):
                writes.add(literal(n.slice) or "*")
            if isinstance(n.value, ast.Attribute) and n.value.attr == "__dict__" and name(n.value.value) in names:
                writes.add("*")
    index.aliases[key] = frozenset(writes)
    return index.aliases[key]


@dataclass(frozen=True, slots=True)
class Authority:
    token: int
    owner: object
    initializer: object
    init_node: ast.FunctionDef | None
    storage: frozenset[str] | None


def authorize(index, caller, cls, labels):
    w, read = index.w, index.reader
    owner = w.classes.get(cls)
    require(owner is not None, "class")
    home, decl = w.definitions[cls]
    require(home.kind is ir.ScopeKind.MODULE and w.single(home, decl.target_var) is decl, "declaration")
    scope(index, home)
    scope(index, owner)
    ident = symbol(read, home, decl.target_var, "CLASS", cls)
    if cls not in index.classes:
        storage = namespace(index, owner, home)
        init, node = None, None
        if "__init__" in w.index.writes.get(cls, ()):
            init, node = method(index, owner, "__init__")
        index.classes[cls] = Authority(ident, owner, init, node, storage)
    auth = index.classes[cls]
    require(auth.token == ident, "class_alias")
    check = _SPECIAL | labels
    for mod in sorted({home.module_qualname, caller.module_qualname}):
        require(not aliases(index, mod, cls) & (check | _LAYOUT | {"*", decl.target_var}), "mutation")
    pristine(read, ident, sorted(check | _LAYOUT))
    for label in sorted(check):
        read.mutation(ident, label)
    return auth


def unescaped(index, auth, call, expr, labels):
    """Accept a fresh ordinary object only if initialization cannot shadow the helper.

    Actuals and omitted defaults are inert values. Optional None tests are
    resolved locally. The witness never specializes a shared formal slot.
    """
    require(all(pure(v) for v in expr.args) and all(k.arg and pure(k.value) for k in expr.keywords),
            "constructor_effect")
    init, node = auth.initializer, auth.init_node
    if init is None:
        require(not call.pos_args and not call.kw_args, "object_init")
        return
    shape = bind(init, call, None, arguments(call))
    require(shape and shape[0], "init_binding")
    receiver = shape[0]
    local(index.reader, init.scope, receiver)
    a = node.args
    require(not a.vararg and not a.kwarg and not a.kwonlyargs, "init_shape")
    params = [n.arg for n in (*a.posonlyargs, *a.args)]
    require(params and params[0] == receiver, "init_receiver")
    require(all(pure(v) for v in a.defaults), "init_defaults")
    values = dict(zip(params[len(params) - len(a.defaults):], a.defaults))
    values.update(zip(params[1:], expr.args))
    values.update({k.arg: k.value for k in expr.keywords})
    require(set(values) == set(params[1:]), "init_parameters")

    def inert(x):
        if pure(x) and not isinstance(x, ast.Lambda):
            return True
        if name(x) in values:
            return True
        return isinstance(x, ast.BoolOp) and all(inert(y) for y in x.values)

    def sequence(rows):
        for row in rows:
            if isinstance(row, ast.Pass):
                continue
            if isinstance(row, ast.If):
                t = row.test
                require(isinstance(t, ast.Compare) and len(t.ops) == 1 and
                        isinstance(t.ops[0], (ast.Is, ast.IsNot)) and name(t.left) in values and
                        isinstance(t.comparators[0], ast.Constant) and t.comparators[0].value is None, "init_guard")
                value = values[name(t.left)]
                is_none = isinstance(value, ast.Constant) and value.value is None
                sequence(row.body if is_none == isinstance(t.ops[0], ast.Is) else row.orelse)
                continue
            if isinstance(row, ast.Assign) and len(row.targets) == 1 and isinstance(row.targets[0], ast.Attribute):
                require(name(row.targets[0].value) == receiver and "__setattr__" not in
                        index.w.index.writes.get(auth.owner.qualname, ()), "init_setter")
                label, value = _mangle(auth.owner.qualname, row.targets[0].attr), row.value
            else:
                require(isinstance(row, ast.Expr) and isinstance(row.value, ast.Call), "init_escape")
                app = row.value
                require(isinstance(app.func, ast.Attribute) and app.func.attr == "__setattr__" and
                        name(app.func.value) == "object" and len(app.args) == 3 and not app.keywords and
                        name(app.args[0]) == receiver, "init_primitive")
                builtin(index, init.scope, "object")
                label, value = literal(app.args[1]), app.args[2]
            # A coarse instance atom may exist even when CPython would raise
            # AttributeError before returning it. A slot declaration removes
            # ordinary storage unless it explicitly includes __dict__.
            storage = auth.storage
            require(storage is None or "__dict__" in storage or label in storage, "init_storage")
            declared = index.w.index.writes.get(auth.owner.qualname, ())
            require(label and label not in labels | _LAYOUT | _SPECIAL and label not in declared and
                    all(label != _mangle(auth.owner.qualname, k) for k in declared) and inert(value),
                    "init_shadow")
    sequence(body(node))
