"""An H-only consistency check for a function copied under an open module branch.

The positive term comes from the stored function and the physical copy. A
GLOBAL_VAR marker has no allocation authority and supplies no target. Every
consumed slot, including the actual global callee, must agree in this revision.
"""

from __future__ import annotations

import ast

from pythonstan.frontend.symbol_index import ProjectSymbolIndex, StaticSymbolKind
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import demand_names_v31 as names, demand_sites_v31 as sites
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.sketch_site_v31 import norm
from pythonstan.tcb_core.lattice import intern_table as ids

EXT = ids.OpenPortKind.EXT_OPEN_TOP
CFG = ids.OpenPortKind.UNRESOLVED_CONFIG


def _matched(ctx, slot, watch, tokens, site=None, kinds=()):
    v = sites.read(ctx, slot, watch)
    require(set(v.v_exact) == set(tokens))
    require(
        {ctx.slots.get_port(k) for k in v.omega_open}
        == {ids.OpenBoundaryPort(kind, site) for kind in kinds}
    )


def _module(ctx, watch, owner, *attrs):
    index = ctx.s._sym_index
    require(isinstance(index, ProjectSymbolIndex) and index._intern is ctx.slots)
    module = index.resolve_qualname(owner.qualname)
    require(
        module is not None
        and ctx.slots.get_atom(module) == ids.AtomDescriptor(ids.AtomKind.MODULE, owner.qualname)
    )
    for name in (None, *attrs):
        key = ids.make_field_slot_desc(module, name)
        if key in ctx.slots._slot_map:
            _matched(ctx, sites.slot(ctx, key), watch, ())
    return module


def _path(nodes, copy, guards=()):
    for node in nodes:
        if isinstance(node, ast.If):
            yield from _path(node.body, copy, (*guards, (node, True)))
            yield from _path(node.orelse, copy, (*guards, (node, False)))
        elif (
            isinstance(node, ast.Assign)
            and _span(node.value) == _span(copy)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == copy.target
            and isinstance(node.value, ast.Name)
            and node.value.id == copy.source
        ):
            yield guards


def _branch(ctx, watch, owner, copy, label):
    # Only open, source-linked predicate calls. Nothing selects their truth value.
    paths = tuple(_path(ctx.lens.modules[owner.qualname].body, copy))
    require(len(paths) == 1 and paths[0])
    terms = []
    for node, flag in paths[0]:
        test = node.test
        require(isinstance(test, ast.Call))
        call = ctx.statement(owner, _span(test), ir.IRCallStmt)
        jump = ctx.statement(owner, _span(node), ir.IRJumpCond)
        require(call and jump and call.target and jump.cond_var == call.target)
        require(jump.raw_pred_kind == "truth" and jump.pred_operands == (call.target,))
        require(
            ctx.single(owner, call.target) is call and call.stmt_id < jump.stmt_id < copy.stmt_id
        )
        key = sites.variable(ctx, owner, call.target)
        value = sites.read(ctx, key, watch)
        sites.read(ctx, sites.slot(ctx, ids.make_call_target_slot_desc(call.stmt_id)), watch)
        require(not value.v_exact and len(value.omega_open) == 1)
        port = ctx.slots.get_port(next(iter(value.omega_open)))
        require(
            port.kind in (EXT, CFG)
            and port.site_stmt_id == call.stmt_id
            and port.target_atom is None
        )
        require(sites.read(ctx, ctx.anchor(call), watch) == value)
        terms.append(f"{norm(owner.qualname)}@{test.lineno}.{test.col_offset}={int(flag)}")
    require(" & ".join(terms) == label)


def _stored(ctx, watch, owner, decl, copy, target):
    # A unique source declaration and a closed branch union with its own
    # ordinary wrapper(s). Do not equate two functions with the same name.
    require(isinstance(decl, ir.IRFuncDef) and isinstance(copy, ir.IRCopyVar))
    require(not copy.may_read_unbound and decl.target_var == copy.source)
    require(ctx.single(owner, copy.source, copy.stmt_id) is decl)
    fn = ctx.signed(target)
    sites.signed(ctx, fn)
    require(fn.scope_id == decl.child_scope_id and fn.parent_scope_id == owner.scope_id)
    token = sites.atom(ctx, sites.variable(ctx, owner, copy.source), watch)
    require(ctx.slots.get_atom(token) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, target))
    require(ctx.s._sym_index.resolve_qualname(target) == token)
    alias = owner.qualname + "." + copy.target
    writers = ctx.writers.get((owner.scope_id, copy.target), ())
    require(len(writers) > 1 and writers[-1] is copy)
    for st in writers[:-1]:
        require(isinstance(st, ir.IRFuncDef) and st.target_var == copy.target)
        require(not st.is_async and not st.is_generator and not st.decorator_vars)
        child = ctx.s._scopes.get(st.child_scope_id)
        require(child and child.parent_scope_id == owner.scope_id and child.qualname == alias)
    value = sites.read(ctx, sites.variable(ctx, owner, copy.target), watch)
    require(not value.omega_open and len(value.v_exact) == 2 and value.v_exact.contains(token))
    require(
        all(
            k == token or ctx.slots.get_atom(k) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, alias)
            for k in value.v_exact
        )
    )
    return value.v_exact


def _marker(ctx, watch, owner, copy, load, operand, callee):
    # Recheck the same direct symbol entry the solver used for a module load.
    index = ctx.s._sym_index
    name = owner.qualname + "." + copy.target
    sym = index._direct_symbols.get(name)
    require(
        sym and sym.kind is StaticSymbolKind.GLOBAL_VAR and sym.defining_scope_id == owner.scope_id
    )
    require(index._module_bindings.get(owner.scope_id, {}).get(copy.target) is copy)
    require(index.resolve_qualname(name) == sym.atom_id)
    require(ctx.slots.get_atom(sym.atom_id) == ids.AtomDescriptor(ids.AtomKind.INSTANCE, name))
    for key in (ctx.anchor(load), operand, callee):
        _matched(ctx, key, watch, (sym.atom_id,), load.stmt_id, (EXT,))


def _check(w, row, closed):
    ctx = w.ctx
    require(ctx and ctx.lens is w.lens and row.family == "branchalias.branch")
    revision = ctx.s.settled_publication()
    require(revision is not None and row.level == "conditional")
    require({"branch-selection", "module-state", "import-phase", "caller-entry"} <= set(row.gaps))
    ops = tuple(st.operation for st in row.path)
    require(len(ops) >= 6 and ops[:3] == ("function", "alias-write", "import"))
    require(ops[-3:] == ("branch-selection", "selection-sha256", "bind"))
    via_load = ops[-4] == "module-read"
    extra = ops[3:-4] if via_load else ops[3:-3]
    require(all(k == "lexical-function" for k in extra))
    (owner, decl), (other, copy), (home, imp) = (w.layout[p.site] for p in row.path[:3])
    host, call = w.layout[row.statement]
    require(other is owner and home is not owner and host.kind is ir.ScopeKind.FUNCTION)
    require(owner.kind is home.kind is ir.ScopeKind.MODULE and isinstance(imp, ir.IRImportStmt))
    for unit in (owner, home):
        sites.clean(ctx, unit)
        require(ctx.module.get(unit.qualname) is unit and "__getattr__" not in unit.local_vars)
        require(ctx.s._mutable_module_classes.isdisjoint(("*", unit.qualname)))
    sites.signed(ctx, host)
    require(host.module_qualname == home.qualname and ctx.single(home, imp.target_var) is imp)
    require(imp.target_var in host.global_vars and imp.target_var not in host.local_vars)
    require(sites.variable(ctx, host, imp.target_var) == sites.variable(ctx, home, imp.target_var))
    package, key = names._import(ctx, home, imp)
    require(isinstance(copy, ir.IRCopyVar))
    watch = {}
    module = _module(ctx, watch, owner, copy.source, copy.target)
    _module(ctx, watch, home, imp.target_var)
    positive = _stored(ctx, watch, owner, decl, copy, row.target)
    _branch(ctx, watch, owner, copy, row.path[-3].symbol)
    expected = {(copy.stmt_id, copy.target)}
    frame = ctx.s._frames
    obs = ctx.s._call_evidence.get((host.scope_id, call.stmt_id))
    if obs is not None:
        require(not obs.callee_closed and obs.opaque_effect and not obs.binding_errors)
        sites.constraint(ctx, host, call)
    else:
        # A dormant host may use only its signed global at this exact source site.
        # The call-target slot is a consistency check, never proof of host entry.
        uid = host.scope_id
        require(not via_load and not extra and uid in frame.scopes)
        require(
            all(
                uid not in group
                for group in (frame.clean, frame.external, frame.active, frame.supported)
            )
        )
    operand = sites.variable(ctx, host, call.func_var)
    callee = sites.slot(ctx, ids.make_call_target_slot_desc(call.stmt_id))
    if via_load:
        expected.add((imp.stmt_id, imp.target_var))
        local, load = w.layout[row.path[-4].site]
        require(local is host and isinstance(load, ir.IRLoadAttr))
        require((package if key is None else package + "." + key) == owner.qualname)
        require(load.base_var == imp.target_var and load.attr_name == copy.target)
        require(ctx.single(host, call.func_var, call.stmt_id) is load)
        require(sites.atom(ctx, sites.variable(ctx, home, imp.target_var), watch) == module)
        _marker(ctx, watch, owner, copy, load, operand, callee)
    else:
        require(
            package == owner.qualname and key == copy.target and call.func_var == imp.target_var
        )
        for slot in (operand, callee):
            _matched(ctx, slot, watch, positive, imp.stmt_id, (EXT, CFG))
    require(expected == closed)
    require(ctx.s.settled_publication() is revision)
    require(all(ctx.s.get_slot_val(key) == value for key, value in watch.items()))


def confirm(engine, row, closed):
    """Fail closed on any missing identity. The common gate still owns publication."""
    if not closed:
        # A previously closed carrier that later becomes mixed must not
        # fall back to the unguarded branch route.
        w = engine.world
        if tuple(st.operation for st in row.path[:3]) != ("function", "alias-write", "import"):
            return True
        owner, copy = w.layout[row.path[1].site]
        if not isinstance(copy, ir.IRCopyVar):
            return True
        writers = w.binding.get((owner.scope_id, copy.target), ())
        return not any(isinstance(st, ir.IRFuncDef) for st in writers)
    try:
        _check(engine.world, row, closed)
    except Refused:
        return False
    return True
