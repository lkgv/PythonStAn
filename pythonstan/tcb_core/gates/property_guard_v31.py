"""Side conditions for read-only, allocation-backed two-hop support.

A certificate is tied to one independently supported bound call and one live
version. A mixed frame cannot be used. An unobserved arm never justifies a negative.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import property_families_v31 as families
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.constraint_builder import ConstraintKind
from pythonstan.tcb_core.lattice import intern_table as ids


def _receivers(index, mod, tree, items):
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef):
            continue
        for fn in cls.body:
            if not isinstance(fn, ast.FunctionDef):
                continue
            for item in families.owned(fn):
                if item in items and isinstance(item.value, ast.Name):
                    index[item.attr].append((".".join((mod, cls.name, fn.name)), item.value.id))
                    items.remove(item)


def deletions(ctx):
    """Keep deletions with a signed lexical receiver distinct from unknown aliases."""
    index = defaultdict(list)
    for mod, tree in ctx.lens.modules.items():
        items = {n for n in ast.walk(tree)
                 if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Del)}
        if not items:
            continue
        _receivers(index, mod, tree, items)
        for item in items:
            index[item.attr].append((None, None))
    return index


def index_deletions(ctx):
    if not hasattr(ctx, "property_deletions"):
        ctx.property_deletions = deletions(ctx)
        ctx.deleted_attribute_names = frozenset(ctx.property_deletions)


def intact(ctx, label, order, watch, *, strict=False):
    index_deletions(ctx)
    if label not in ctx.deleted_attribute_names:
        return
    require(strict or ctx.s._plan.independent_stages)
    for name, key in ctx.property_deletions[label]:
        require(name and (unit := ctx.signed(name)))
        families.audit_receivers(ctx, unit, key, order, watch, strict=strict)


@contextmanager
def sweep(ctx):
    """Index only structure. Rebuild on each settled snapshot, including DRed."""
    routes, stores = defaultdict(list), defaultdict(list)
    for uid, site, bit in ctx.s._frames.routes:
        routes[uid, bit].append(site)
    for item in ctx.s._dynamic:
        if item.kind is ConstraintKind.STORE_ATTR:
            stores[item.member_name].append(item)
    index_deletions(ctx)
    ctx.property_routes, ctx.property_stores = routes, stores
    try:
        yield
    finally:
        del ctx.property_routes, ctx.property_stores
        if hasattr(ctx, "plain_incoming"):
            del ctx.plain_incoming


def available(ctx, unit):
    f = ctx.s._frames
    uid = unit.scope_id
    if uid not in f.scopes:
        return True
    if not ctx.s._plan.independent_stages or uid in f.external:
        return False
    if uid in f.clean:
        return uid not in f.active
    return uid in f.active and uid in f.supported


def _binding(ctx, unit, site, watch):
    # The supported bit alone could come from another argument or from
    # synthetic entry. Insist on this callee, a real bound call and its receiver.
    if site not in ctx.by_stmt:
        return None
    caller, call = ctx.by_stmt[site]
    if caller.scope_id in ctx.s._frames.scopes or ctx.signed(caller.qualname) is not caller:
        return None
    if not isinstance(call, ir.IRCallStmt) or not compatible(unit.param_sig, call, True):
        return None
    if not any(e.provenance == "Exact" and e.callee_qualname == unit.qualname
               for e in ctx.s._calls_by_stmt.get(site, ())):
        return None
    return _bound_receiver(ctx, unit, site, watch)


def _bound_receiver(ctx, unit, site, watch):
    anchor = ctx.slots._slot_map.get(ids.make_call_target_slot_desc(site))
    require(anchor is not None)
    targets = ctx.read(anchor, watch)
    require(not targets.v_heur and 1 <= len(targets.v_exact) <= 4)
    bound = [ctx.slots.get_atom(ids.AtomId(i)) for i in targets.v_exact]
    matching = [b for b in bound
                if b.kind is ids.AtomKind.BOUND_METHOD and b.qualname == unit.qualname]
    require(len(matching) == 1 and matching[0].receiver_atom is not None)
    return matching[0].receiver_atom


def entry(ctx, unit, watch):
    if unit.scope_id not in ctx.s._frames.scopes:
        return None
    require(available(ctx, unit))
    f, uid = ctx.s._frames, unit.scope_id
    bit = int(uid in f.active)
    for site in sorted(ctx.property_routes.get((uid, bit), ())):
        branch = watch.copy()
        try:
            atom = _binding(ctx, unit, site, branch)
        except Refused:
            continue
        if atom is not None:
            watch.update(branch)
            return uid, bit, site, atom
    raise Refused


def receivers(ctx, unit, key, watch, incoming):
    """Read only the version attested by the incoming call, never its public join."""
    frames = ctx.s._frames
    slot = ctx.source(unit, key)
    require(available(ctx, unit))
    if incoming is None:
        require(slot not in frames.mapping and frames.public_peer(slot) is None)
        value = ctx.read(slot, watch)
        require(not value.v_heur and bool(value.v_exact))
        return value.v_exact
    uid, bit, _, atom = incoming
    require(uid == unit.scope_id and uid == frames.owner.get(slot))
    source = frames.version(slot, bit)
    require(frames.public_peer(source) is None)
    value = ctx.read(source, watch)
    require(not value.v_heur and value.v_exact.contains(atom))
    return (atom,)


def guarded(ctx, unit, write, links, producer, incoming):
    if incoming is None:
        return replace(write, uses=links)
    frames = ctx.s._frames
    uid, bit, site, _ = incoming
    require(available(ctx, unit) and not write.narrow)
    slots = [ctx.anchor(producer), *(i for link in links for i in (link.operand, link.anchor))]
    require(all(frames.owner.get(i) == uid and i in frames.mapping for i in slots))
    require(write.slot == frames.version(slots[0], bit))
    mapped = tuple(replace(link, operand=frames.version(link.operand, bit),
                           anchor=frames.version(link.anchor, bit)) for link in links)
    return replace(write, uses=mapped, entry=(uid, bit, site))


def source_stores(ctx):
    """A missing transfer for a source assignment is not evidence of absence."""
    if not hasattr(ctx, "property_store_sites"):
        sites = defaultdict(list)
        for mod, tree in ctx.lens.modules.items():
            for item in ast.walk(tree):
                if isinstance(item, ast.Attribute) and isinstance(item.ctx, ast.Store):
                    sites[item.attr].append((mod, _span(item)))
        ctx.property_store_sites = sites
    return ctx.property_store_sites


def _stores(ctx, field):
    """Require every native store to match a concrete source instruction."""
    writes = ctx.s._attribute_writes
    require(None not in writes and "*" not in writes)
    if hasattr(ctx, "property_stores"):
        active = ctx.property_stores.get(field, ())
    else:
        active = [a for a in ctx.s._dynamic if a.kind is ConstraintKind.STORE_ATTR
                  and a.member_name == field]
    stores = ctx.stores.get(field, ())
    # A split receiver may have two constraints at the same signed
    # instruction. Check every distinct source and both live versions.
    require(active and {a.stmt_id for a in active} == {st.stmt_id for st in stores})
    expected = source_stores(ctx).get(field, ())
    require(len(expected) == len(stores))
    require(set(expected) == {(ctx.by_stmt[st.stmt_id][0].module_qualname, _span(st))
                              for st in stores})
    for item in active:
        unit, store = ctx.by_stmt[item.stmt_id]
        require(ctx.signed(unit.qualname) is unit and item.scope_id == unit.scope_id)
        require(isinstance(store, ir.IRStoreAttr) and store.attr_name == field)
        slot = families.existing_slot(ctx, unit, store.base_var)
        require(item.dst_slot == ctx.s._frames.version(slot, item.provenance_bit))
    return stores


def _adjacent(ctx, unit, store, creation, cls):
    # A side-effect-free assignment to a freshly constructed bare object.
    # All three statements must be adjacent at module level and signed.
    require(unit.kind is ir.ScopeKind.MODULE and cls.module_qualname == unit.qualname)
    tree = ctx.lens.modules[unit.qualname]
    decl = ctx.lens.classes[cls.qualname]
    require(len(decl.body) == 1 and isinstance(decl.body[0], ast.Pass))
    require(decl in tree.body and not decl.decorator_list and not decl.keywords)
    pos = tree.body.index(decl) + 1
    match tree.body[pos:pos+2]:
        case [ast.Assign(targets=[ast.Name(id=v)], value=ast.Call(
                func=ast.Name(id=name), args=[], keywords=[]) as call),
              ast.Assign(targets=[ast.Attribute(value=ast.Name(id=alias), attr=label)],
                         value=ast.Constant()) as assignment]:
            require(v == alias == store.base_var and name == decl.name and label == store.attr_name)
            require(ctx.single(unit, v) is creation and _span(call) == _span(creation))
            require(assignment.lineno == store.span.start_line)
            return
    raise Refused


def _fresh(ctx, unit, store, value, creation, cls, watch):
    # A constructor can carry the generic extension fallback even for
    # 'class C: pass'. Prove the nominal, zero-argument allocation independently.
    require(len(value.v_exact) == 1 and len(value.omega_open) == 1)
    port = ctx.slots.get_port(ids.PortId(next(iter(value.omega_open))))
    require(port.kind is ids.OpenPortKind.EXT_OPEN_TOP and port.site_stmt_id == creation.stmt_id)
    require(not (creation.kw_args or creation.pos_args or cls.free_vars))
    _adjacent(ctx, unit, store, creation, cls)
    key = ids.make_call_target_slot_desc(creation.stmt_id)
    slot = ctx.slots._slot_map.get(key)
    require(slot is not None)
    atom = ctx.sole(slot, watch)
    expected = ids.AtomDescriptor(ids.AtomKind.CLASS, cls.qualname)
    require(atom is not None and ctx.slots.get_atom(atom) == expected)


def _separate(ctx, store, family, watch, *, strict=False):
    """Account for an unrelated lexical writer and every live receiver it has."""
    unit, _ = ctx.by_stmt[store.stmt_id]
    require(ctx.signed(unit.qualname) is unit)
    # A hierarchy or storage reassignment can destroy the very separation
    # used below. For a class change check both the old and new family.
    require(store.attr_name not in {"__bases__", "__mro__", "__dict__"})
    if store.attr_name == "__class__":
        require(unit.scope_id not in ctx.s._frames.scopes)
        new = ctx.sole(families.existing_slot(ctx, unit, store.value_var), watch)
        require(new is not None and ctx.slots.get_atom(new).kind is ids.AtomKind.CLASS)
        families.disjoint(ctx, ctx.slots.get_atom(new).qualname, family, watch)
    if families.method_owner(ctx, unit, store.base_var):
        families.audit_receivers(ctx, unit, store.base_var, family, watch, strict=strict)
        return
    require(unit.scope_id not in ctx.s._frames.scopes)
    value = ctx.read(families.existing_slot(ctx, unit, store.base_var), watch)
    require(value.v_exact and not value.v_heur and (not strict or not value.omega_open))
    for index in value.v_exact:
        obj = ctx.slots.get_atom(ids.AtomId(index))
        if obj.kind is ids.AtomKind.MODULE:
            require(family and not value.omega_open and not store.attr_name.startswith("__"))
            require(obj.qualname in ctx.module)
            require(ctx.signed(obj.qualname) is ctx.module[obj.qualname])
            require(all(ctx.signed(q).module_qualname != obj.qualname for q in family))
            continue
        if obj.kind is ids.AtomKind.CLASS:
            require(not value.omega_open and not store.attr_name.startswith("__"))
            families.disjoint(ctx, obj.qualname, family, watch)
            continue
        require(obj.kind is ids.AtomKind.INSTANCE and obj.alloc_stmt_id in ctx.by_stmt)
        hierarchy = families.disjoint(ctx, obj.class_qualname, family, watch)
        cls = ctx.signed(obj.class_qualname)
        require(all(store.attr_name not in ctx.signed(q).local_vars for q in hierarchy))
        _, creation = ctx.by_stmt[obj.alloc_stmt_id]
        require(isinstance(creation, ir.IRCallStmt))
        if value.omega_open:
            require(all("__init__" not in ctx.signed(q).local_vars for q in hierarchy))
            _fresh(ctx, unit, store, value, creation, cls, watch)
        slot = ctx.anchor(creation)
        require(slot is not None and ctx.read(slot, watch).v_exact.contains(index))


def _dependencies(ctx, order):
    # Implicit class roots use the interpreter's object. They do not read the
    # module name 'object'. Explicit bases and supported setters do read it.
    names = {"__build_class__"}
    for cls in order:
        body = ctx.lens.classes[cls]
        names.add(body.name)
        unit = ctx.signed(cls)
        require(unit)
        aliases = ctx.lens.imports.get(unit.module_qualname, {})
        for fn in body.body:
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in fn.decorator_list:
                    key = getattr(dec, "attr", getattr(dec, "id", None))
                    if isinstance(dec, ast.Name):
                        key = aliases.get(dec.id, dec.id).rpartition(".")[2]
                    if key in {"property", "cached_property", "classmethod", "staticmethod"}:
                        names.add(key)
        if body.keywords or any(isinstance(d, ast.Call) for d in body.decorator_list):
            names.update(("ABCMeta", "add_metaclass", "mro", "__call__", "__prepare__", "__init__"))
        if body.decorator_list:
            names.update(("final", "register"))
        if "__setattr__" in unit.local_vars:
            names.add("object")
        if any(isinstance(b, ast.Name) and b.id == "object" for b in body.bases):
            names.add("object")
    return names


def namespace(ctx, order, watch, *, strict=False):
    index_deletions(ctx)
    changed = ctx.s._attribute_writes | ctx.deleted_attribute_names
    overlap = _dependencies(ctx, order).intersection(changed)
    if not overlap:
        return
    require(strict or ctx.s._plan.independent_stages)
    for key in sorted(overlap):
        require(key not in getattr(ctx, "deleted_attribute_names", ()))
        for store in _stores(ctx, key):
            _separate(ctx, store, order, watch, strict=strict)


def unique(ctx, field, order, watch, *, strict=False):
    """One ordinary, signed self store in the full receiver hierarchy."""
    intact(ctx, field, order, watch, strict=strict)
    stores = _stores(ctx, field)
    require(len(stores) == 1 or strict or ctx.s._plan.independent_stages)
    active = []
    for store in stores:
        unit, _ = ctx.by_stmt[store.stmt_id]
        if families.method_owner(ctx, unit, store.base_var) in order:
            active.append(store)
        else:
            _separate(ctx, store, order, watch, strict=strict)
    require(len(active) == 1)
    return active[0]


def literal_default(ctx, order, prop, watch):
    """Recognize only direct non-descriptor class constants, with a live slot."""
    for cls in order:
        unit = ctx.signed(cls)
        if prop not in unit.local_vars:
            continue
        value = ctx.single(unit, prop)
        if not isinstance(value, ir.IRAssignConst):
            return False
        if value.lit_kind not in (ir.LiteralKind.NONE, ir.LiteralKind.INT, ir.LiteralKind.BOOL):
            return False
        direct = ctx.lens.classes[cls].body
        require(any(_constant(node, prop, value.lit_val) for node in direct))
        actual = ctx.read(families.existing_slot(ctx, unit, prop), watch)
        require(actual.is_closed_exact() and len(actual.v_exact) == 1 and not actual.v_heur)
        obj = ctx.slots.get_atom(ids.AtomId(next(iter(actual.v_exact))))
        require(obj.kind in (ids.AtomKind.CONST_NONE, ids.AtomKind.CONST_INT,
                             ids.AtomKind.CONST_BOOL))
        require(type(obj.const_val) is type(value.lit_val) and obj.const_val == value.lit_val)
    return True


def _constant(node, label, value):
    match node:
        case ast.Assign(targets=[ast.Name(id=key)], value=ast.Constant(value=literal)):
            return key == label and type(literal) is type(value) and literal == value
    return False
