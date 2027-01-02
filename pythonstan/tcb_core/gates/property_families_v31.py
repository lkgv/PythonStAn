"""Source identity and disjointness for class-local interference checks.

The implicit root is not an alias between two unrelated classes. An unresolved
ancestor, rebinding or possible shared descendant defeats separation.
"""
from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.frontend.symbol_index import resolve_relative_qualname
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.lattice import intern_table as ids


def spelling(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    require(isinstance(node, ast.Name))
    return ".".join((node.id, *reversed(parts)))


def imported(ctx, mod, expr):
    """Resolve import aliases without accepting an arbitrary dotted suffix."""
    name = spelling(expr)
    head, sep, tail = name.partition(".")
    unit = ctx.module.get(mod)
    require(unit and ctx.signed(mod) is unit)
    stmt = ctx.single(unit, head)
    require(isinstance(stmt, ir.IRImportStmt) and stmt.imported_symbol != "*")
    actual = ctx.lens.imports.get(mod, {}).get(head)
    require(actual and not head.startswith("__"))
    return actual + sep + tail


def provider(ctx, target):
    """Follow at most two explicit re-exports to a missing upstream provider.

    A project-local definition, dynamic module or a possible rebind does not
    count as an imported external base. Only a positive leaf reads this path.
    """
    seen = set()
    for _ in range(3):
        require(target not in ctx.lens.classes and target not in ctx.lens.defs)
        require(target not in seen and target not in ctx.module)
        seen.add(target)
        source, _, label = target.rpartition(".")
        require(source and label)
        if source not in ctx.module:
            require(source.split(".")[0] not in ctx.module)
            return target
        unit = ctx.module[source]
        require("__getattr__" not in unit.local_vars and label not in ctx.s._attribute_writes)
        require(not any(isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*"
                        for st in unit.stmts))
        target = imported(ctx, source, ast.Name(id=label))
    raise Refused


def _standard(ctx, module, expr, path):
    """Match a direct absolute import, including aliases, never a dotted suffix."""
    root, label = path.split(".")
    require(imported(ctx, module.qualname, expr) == path)
    require(root not in ctx.module and path not in ctx.module)
    key, _, rest = spelling(expr).partition(".")
    st = ctx.single(module, key)
    require(st.relative_level == 0 and st.module_qualname == root)
    require((st.imported_symbol, rest) in ((None, label), (label, "")))
    require(any(isinstance(n, (ast.Import, ast.ImportFrom)) and _span(n) == _span(st)
                for n in ctx.lens.modules[module.qualname].body))


def _identity(ctx, module, expr):
    """Recognize a signed, single-argument class identity, without opaque effects."""
    if not isinstance(expr, ast.Name):
        return False
    binding = ctx.single(module, expr.id)
    if not isinstance(binding, ir.IRFuncDef) or binding.decorator_vars:
        return False
    target = ctx.s._scopes.get(binding.child_scope_id)
    require(target and ctx.signed(target.qualname) is target)
    info = ctx.lens.defs.get(target.qualname)
    require(info and isinstance(info.node, ast.FunctionDef))
    args = info.node.args
    names = args.posonlyargs + args.args
    require(len(names) == 1 and not (args.defaults or args.kwonlyargs or args.vararg or args.kwarg))
    match info.node.body:
        case [ast.Return(value=ast.Name(id=key))]:
            return names[0].arg == key
    return False


def _registration(ctx, module, receiver):
    """Registration on an ordinary ABC returns the candidate class itself.

    Use explicitly bound abstract protocols only. A method called register
    on another class can replace or mutate its input and is not sufficient.
    """
    require("register" not in ctx.s._attribute_writes)
    target = imported(ctx, module.qualname, receiver)
    base, _, label = target.rpartition(".")
    require(label not in ctx.s._attribute_writes and base not in ctx.module)
    if target in {"vine.Thenable", "vine.abstract.Thenable"}:
        require("vine" not in ctx.module)
        return
    require(base == "collections.abc" and "collections" not in ctx.module)
    require(label in {"Collection", "Iterator", "Iterable", "Callable", "Mapping",
                      "MutableMapping", "Sequence", "MutableSequence", "Set", "MutableSet"})


def _decorator(ctx, module, items):
    match items:
        case [ast.Call(func=factory, args=[meta], keywords=[])]:
            _standard(ctx, module, factory, "six.add_metaclass")
            _standard(ctx, module, meta, "abc.ABCMeta")
            return
        case [ast.Attribute(value=receiver, attr="register")]:
            _registration(ctx, module, receiver)
            return
        case [expr]:
            if _identity(ctx, module, expr):
                return
            _standard(ctx, module, expr, "typing.final")
            require("final" not in ctx.s._attribute_writes)
            return
    raise Refused


def _meta(ctx, mod, node):
    if not node.keywords:
        return
    require(len(node.keywords) == 1 and node.keywords[0].arg == "metaclass")
    expr = node.keywords[0].value
    _standard(ctx, mod, expr, "abc.ABCMeta")
    require("ABCMeta" not in ctx.s._attribute_writes)


def _class_binding(ctx, module, source, definition):
    if not source.decorator_list:
        require(ctx.single(module, source.name) is definition)
        return
    _decorator(ctx, module, source.decorator_list)
    writes = ctx.writers[module.scope_id, source.name]
    require(len(writes) == 2 and writes[0] is definition)
    call = writes[1]
    require(isinstance(call, ir.IRCallStmt) and call.target == source.name)
    require(call.pos_args == ((source.name, False),) and not call.kw_args)
    require(definition.decorator_vars == (call.func_var,))
    expr = source.decorator_list[0]
    if isinstance(expr, ast.Call):
        make = ctx.single(module, call.func_var, definition.stmt_id)
        require(isinstance(make, ir.IRCallStmt) and _span(make) == _span(expr) == _span(call))
    else:
        require(_span(call) == _span(expr))


def bound(ctx, module, label, name):
    if name == module.qualname + "." + label:
        unit = ctx.signed(name)
        require(unit and unit.scope_id in ctx.class_nodes)
        source = ctx.lens.classes.get(name)
        mod, definition = ctx.class_nodes[unit.scope_id]
        require(module is mod and source is not None)
        _class_binding(ctx, mod, source, definition)
        return
    require(isinstance(ctx.single(module, label), ir.IRImportStmt))


def declaration(ctx, name):
    unit = ctx.signed(name)
    require(unit and unit.kind is ir.ScopeKind.CLASS and unit.scope_id in ctx.class_nodes)
    source = ctx.lens.classes.get(name)
    mod, definition = ctx.class_nodes[unit.scope_id]
    require(mod.kind is ir.ScopeKind.MODULE and ctx.signed(mod.qualname) is mod)
    require(source and source in ctx.lens.modules[mod.qualname].body)
    require(unit.parent_scope_id == mod.scope_id and unit.module_qualname == mod.qualname)
    require(source.name == definition.target_var and name == mod.qualname + "." + source.name)
    require(ctx.statement(mod, _span(source), ir.IRClassDef) is definition)
    require(len(definition.base_vars) == len(source.bases))
    meta = definition.metaclass_var
    require(bool(source.keywords) == bool(meta))
    require(definition.keyword_vars == ((("metaclass", meta),) if meta else ()))
    require(len(definition.decorator_vars) == len(source.decorator_list))
    _class_binding(ctx, mod, source, definition)
    _meta(ctx, mod, source)
    require(not unit.free_vars)
    require(not ({"__getattribute__", "__getattr__", "__new__", "__delattr__", "__slots__",
                  "__init_subclass__", "__dict__", "__class__"} & unit.local_vars))
    require(not any(isinstance(x, ir.IRImportStmt) and x.imported_symbol == "*" for x in mod.stmts))
    return mod, source


def existing_slot(ctx, unit, name):
    """Mirror native variable lookup without allocating identities during publication."""
    cell = dict((*unit.cell_bindings, *unit.free_bindings)).get(name)
    if cell is not None:
        desc = ids.SlotDescriptor(ids.SlotKind.CELL, cell, "")
    elif unit.param_sig is not None and name in ctx.s._parameters(unit.param_sig):
        desc = ids.SlotDescriptor(ids.SlotKind.PARAM, unit.scope_id, name)
    else:
        owner = ctx.module[unit.module_qualname] if name in unit.global_vars else unit
        desc = ids.make_var_slot_desc(owner.scope_id, name)
    slot = ctx.slots._slot_map.get(desc)
    require(slot is not None and slot not in ctx.s._suspended_coarse_edges)
    return slot


def resolve(ctx, mod, expr, watch):
    """A local class or an actual import. Never accept Lens's global-name fallback."""
    head, _, tail = spelling(expr).partition(".")
    module = ctx.module[mod]
    target = mod + "." + head
    if not tail and target in ctx.lens.classes:
        bound(ctx, module, head, target)
        return target
    if isinstance(ctx.single(module, head), ir.IRImportStmt):
        target = imported(ctx, mod, expr)
        if target in ctx.lens.classes and "." not in tail:
            actual = ctx.read(existing_slot(ctx, module, head), watch)
            require(len(actual.v_exact) == 1 and not actual.v_heur)
            expected = (ids.AtomDescriptor(ids.AtomKind.MODULE, target.rpartition(".")[0])
                        if tail else ids.AtomDescriptor(ids.AtomKind.CLASS, target))
            require(ctx.slots.get_atom(next(iter(actual.v_exact))) == expected)
            return target
    # A lexical alias or an explicit package re-export requires proof at each hop.
    from pythonstan.tcb_core.gates import demand_names_v31
    return demand_names_v31.resolve(ctx, mod, expr, watch)


def lineage(ctx, name, watch=None):
    from pythonstan.tcb_core.gates import property_order_v31 as mro
    result = set(mro.linearized(ctx, name, {} if watch is None else watch))
    require(all(not ctx._custom_lookup(ctx.signed(q)) for q in result))
    for cls in result:
        node = ctx.lens.classes[cls]
        if node.keywords or any(isinstance(d, ast.Call) for d in node.decorator_list):
            # Do not recursively use the writer itself to prove the trusted
            # metaclass and decorator implementations were unmodified.
            require(ctx.s._attribute_writes.isdisjoint({
                "ABCMeta", "add_metaclass", "mro", "__call__", "__prepare__",
            }))
    return result


def _aliases(ctx):
    """Potential base names only. Never use this index to resolve a declaration."""
    aliases = defaultdict(set)
    for mod, tree in ctx.lens.modules.items():
        for key, target in ctx.lens.imports.get(mod, {}).items():
            if key != "*":
                aliases[mod + "." + key].add(target)
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and any(a.name == "*" for a in stmt.names):
                home = resolve_relative_qualname(
                    mod, mod in ctx.lens.packages, stmt.module, stmt.level,
                )
                if home:
                    aliases[mod + ".*"].add(home)
            if isinstance(stmt, ast.Assign):
                try:
                    value = spelling(stmt.value)
                except Refused:
                    continue
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        aliases[mod + "." + target.id].add(mod + "." + value)
    return aliases


def _possible(ctx, aliases, mod, base):
    try:
        word = spelling(base)
    except Refused:
        return set()
    if word == "object" and "object" not in ctx.module[mod].local_vars:
        return {"builtins.object"}
    pending, seen = [mod + "." + word], set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        require(len(seen) < 64)
        seen.add(name)
        key = name
        while key:
            for other in aliases.get(key, ()):
                pending.append(other + name[len(key):])
            if key != name:
                for source in aliases.get(key + ".*", ()):
                    pending.append(source + name[len(key):])
            key = key.rpartition(".")[0]
    return seen.intersection(ctx.lens.classes)


def _extraction(reads, mod, node):
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
        reads[node.attr].append((mod, node.value))
    if (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
            and isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str)):
        value = node.value
        if isinstance(value, ast.Attribute) and value.attr == "__dict__":
            reads[node.slice.value].append((mod, value.value))
        if (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                and value.func.id == "vars" and len(value.args) == 1):
            reads[node.slice.value].append((mod, value.args[0]))
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "getattr" and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
        reads[node.args[1].value].append((mod, node.args[0]))


def _children(ctx):
    """Include a possible diamond through explicit aliases or a package re-export."""
    children, uncertain = defaultdict(set), set()
    aliases = _aliases(ctx)
    ctx.property_aliases = aliases
    reads = ctx.property_class_reads = defaultdict(list)
    names = {node: name for name, node in ctx.lens.classes.items()}
    for mod, tree in ctx.lens.modules.items():
        for node in ast.walk(tree):
            _extraction(reads, mod, node)
            if isinstance(node, ast.ClassDef):
                bases = node.bases
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id == "type" and len(node.args) == 3
                  and isinstance(node.args[1], ast.Tuple)):
                bases = node.args[1].elts
            else:
                continue
            child = names.get(node, (mod, _span(node)))
            for base in bases:
                parents = _possible(ctx, aliases, mod, base)
                if len(parents) != 1:
                    uncertain.add(child)
                for parent in parents:
                    children[parent].add(child)
    return children, uncertain


def descendants(ctx, name):
    if not hasattr(ctx, "local_descendants"):
        ctx.property_children, ctx.property_uncertain = _children(ctx)
        ctx.local_descendants = {}
    if name not in ctx.local_descendants:
        children = ctx.property_children
        found, todo = set(), list(children.get(name, ()))
        while todo:
            child = todo.pop()
            if child not in found:
                found.add(child)
                todo.extend(children.get(child, ()))
        ctx.local_descendants[name] = found
    return ctx.local_descendants[name]


def disjoint(ctx, name, family, watch=None):
    """Reject related classes even when the writer has no live instances yet."""
    other = lineage(ctx, name, watch)
    require(other.isdisjoint(family))
    writers = set(other)
    for cls in other:
        writers.update(descendants(ctx, cls))
    require(writers.isdisjoint(ctx.property_uncertain))
    for cls in family:
        branch = descendants(ctx, cls)
        require(cls not in writers and branch.isdisjoint(writers))
        require(branch.isdisjoint(ctx.property_uncertain))
    return other


def owned(method):
    queue = list(method.body)
    while queue:
        item = queue.pop()
        if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda,
                             ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        yield item
        queue.extend(ast.iter_child_nodes(item))


def method_owner(ctx, unit, name):
    if unit.kind is not ir.ScopeKind.FUNCTION or ctx.signed(unit.qualname) is not unit:
        return None
    cls = ctx.s._scopes.get(unit.parent_scope_id)
    if not cls or cls.kind is not ir.ScopeKind.CLASS:
        return None
    fn = ctx.lens.defs.get(unit.qualname)
    if not fn or fn.node.decorator_list or not isinstance(fn.node, ast.FunctionDef):
        return None
    owner = ctx.lens.classes.get(cls.qualname)
    if not owner or fn.node not in owner.body or fn.owner != cls.qualname:
        return None
    binding = ctx.single(cls, fn.node.name)
    if not isinstance(binding, ir.IRFuncDef) or binding.child_scope_id != unit.scope_id:
        return None
    args = fn.node.args.posonlyargs + fn.node.args.args
    if not args or args[0].arg != name or ctx.writers.get((unit.scope_id, name)):
        return None
    if name in (unit.cell_vars | unit.free_vars):
        return None
    return cls.qualname


def _synthetic_entry(ctx, unit, value, watch):
    """Only the library's own argument placeholder, never an open project call."""
    require(len(value.omega_open) == 1)
    port = ctx.slots.get_port(next(iter(value.omega_open)))
    require(port.kind is ids.OpenPortKind.UNRESOLVED_PARAM and port.target_atom is not None)
    expected = ids.AtomDescriptor(ids.AtomKind.FUNCTION, unit.qualname)
    require(ctx.slots.get_atom(port.target_atom) == expected)
    require(any(op.synthetic_entry and op.stmt_id == port.site_stmt_id for op in ctx.s._dynamic))
    slot = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(port.site_stmt_id))
    require(slot is not None)
    target = ctx.read(slot, watch)
    require(not target.v_heur and len(target.v_exact) == 1)
    require(target.v_exact.contains(port.target_atom))


def _bound_only(ctx, owner, label):
    """A class-qualified extraction can pass an arbitrary first argument."""
    if not hasattr(ctx, "property_class_access"):
        ctx.property_class_access = {}
    if label not in ctx.property_class_access:
        seen = set()
        for mod, expr in ctx.property_class_reads.get(label, ()):
            seen.update(_possible(ctx, ctx.property_aliases, mod, expr))
        ctx.property_class_access[label] = seen
    exposed = ctx.property_class_access[label]
    require(owner not in exposed and descendants(ctx, owner).isdisjoint(exposed))


def audit_receivers(ctx, unit, name, family, watch, *, strict=False):
    """Use another method's versions only to veto, never to infer a receiver."""
    owner = method_owner(ctx, unit, name)
    require(owner and unit.scope_id not in ctx.s._frames.external)
    disjoint(ctx, owner, family, watch)
    _bound_only(ctx, owner, unit.qualname.rpartition(".")[2])
    frames = ctx.s._frames
    slot = existing_slot(ctx, unit, name)
    if unit.scope_id in frames.scopes:
        require(slot in frames.mapping and frames.owner.get(slot) == unit.scope_id)
    for checked in sorted({slot, frames.version(slot, 1)}):
        require(checked not in ctx.s._suspended_coarse_edges)
        value = ctx.read(checked, watch)
        require(not value.v_heur)
        if value.omega_open:
            require(not strict)
            _synthetic_entry(ctx, unit, value, watch)
        for index in value.v_exact:
            obj = ctx.slots.get_atom(index)
            require(obj.kind is ids.AtomKind.INSTANCE)
            disjoint(ctx, obj.class_qualname, family, watch)
