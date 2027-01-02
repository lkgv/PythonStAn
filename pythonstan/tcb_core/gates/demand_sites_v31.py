"""Read signed statement, slot and call identities without interning anything."""

from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.graph.cfg_model import BlockId, EdgeChannel
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.constraint_builder import ConstraintKind
from pythonstan.tcb_core.lattice import intern_table as ids


def signed(ctx, unit):
    require(unit and ctx.signed(unit.qualname) is unit)
    require(unit.module_qualname not in ctx.residuals)
    require(ctx.s._scopes.get(unit.scope_id) is unit)


def _signature(sig, args):
    require(sig.posonly_params == tuple(a.arg for a in args.posonlyargs))
    require(sig.pos_or_kw_params == tuple(a.arg for a in args.args))
    require(sig.kwonly_params == tuple(a.arg for a in args.kwonlyargs))
    require(sig.vararg_name == (args.vararg.arg if args.vararg else None))
    require(sig.kwarg_name == (args.kwarg.arg if args.kwarg else None))


def function(ctx, unit):
    signed(ctx, unit)
    require(ctx.s._attribute_writes.isdisjoint({"__code__", "__defaults__", "__kwdefaults__"}))
    require(unit.kind is ir.ScopeKind.FUNCTION and unit.param_sig is not None)
    require(unit.scope_id not in ctx.s._suspending and not unit.is_comprehension)
    node = ck.source(ctx, unit)
    require(isinstance(node, ast.FunctionDef) and not node.decorator_list)
    _signature(unit.param_sig, node.args)
    owner = ctx.s._scopes.get(unit.parent_scope_id)
    signed(ctx, owner)
    require(owner.kind in (ir.ScopeKind.CLASS, ir.ScopeKind.MODULE))
    require(unit.qualname == owner.qualname + "." + node.name)
    scope = (
        ctx.lens.classes.get(owner.qualname)
        if owner.kind is ir.ScopeKind.CLASS
        else ck.source(ctx, owner)
    )
    require(scope and node in scope.body)
    definition = ctx.single(owner, node.name)
    require(isinstance(definition, ir.IRFuncDef) and definition.child_scope_id == unit.scope_id)
    require(
        not definition.decorator_vars and not definition.is_async and not definition.is_generator
    )
    require(ctx.statement(owner, _span(node), ir.IRFuncDef) is definition)
    return node


def clean(ctx, unit, site=None):
    """Only read unsplit frames or the exclusive clean version of this ingress."""
    signed(ctx, unit)
    uid, frames = unit.scope_id, ctx.s._frames
    require(uid not in frames.external and uid not in frames.active)
    if uid in frames.scopes:
        require(uid in frames.clean)
        if site is not None:
            require((uid, site, 0) in frames.routes and (uid, site, 1) not in frames.routes)


def slot(ctx, desc):
    result = ctx.slots._slot_map.get(desc)
    require(result is not None and not desc.version_tag)
    require(result not in ctx.s._suspended_coarse_edges)
    require(ctx.s._frames.public_peer(result) is None)
    return result


def variable(ctx, unit, name):
    require(name not in unit.free_vars | unit.cell_vars)
    sig = unit.param_sig
    if sig and name in ctx.s._parameters(sig):
        return slot(ctx, ids.SlotDescriptor(ids.SlotKind.PARAM, unit.scope_id, name))
    if name in unit.global_vars:
        unit = ctx.module[unit.module_qualname]
    return slot(ctx, ids.make_var_slot_desc(unit.scope_id, name))


def read(ctx, key, watch):
    require(key is not None and slot(ctx, ctx.slots.get_slot(key)) == key)
    value = ctx.read(key, watch)
    require(not value.v_heur)
    return value


def atom(ctx, key, watch, *, closed=True):
    value = read(ctx, key, watch)
    require(len(value.v_exact) == 1 and (not closed or not value.omega_open))
    return ids.AtomId(next(iter(value.v_exact)))


def allocation_ports(ctx, value, site):
    """Only the constructor's own extension can accompany a concrete operand."""
    for index in value.omega_open:
        require(
            ctx.slots.get_port(index) == ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site)
        )


def parameter_ports(ctx, value):
    """Unions at formals may contain other ingresses, never an external mutation."""
    revision = ctx.s.settled_publication()
    require(revision is not None and getattr(ctx, "demand_constraint_revision", None) is revision)
    for index in value.omega_open:
        port = ctx.slots.get_port(index)
        site = port.site_stmt_id
        if site < 0:
            require(site in ctx.demand_synthetic)
            if port.kind is ids.OpenPortKind.UNRESOLVED_PARAM:
                require(port.target_atom is not None)
                continue
        else:
            require(site in ctx.by_stmt and isinstance(ctx.by_stmt[site][1], ir.IRCallStmt))
            if port.kind is ids.OpenPortKind.OPEN_STAR_KWARG:
                continue
        require(port.kind is ids.OpenPortKind.EXT_OPEN_TOP and port.target_atom is None)


def _linear(ctx, unit):
    """Use CFG order. A nested producer can have a larger ID than its consumer."""
    result = {}
    cfg = ctx.s._sym_index.get_cfg(unit.scope_id)
    require(cfg and cfg.scope_id == unit.scope_id)
    previous = cfg.entry_block
    for i, st in enumerate(unit.stmts):
        block = BlockId(st.stmt_id)
        edges = tuple(e for e in cfg.succs(previous) if e.channel is not EdgeChannel.EXCEPTION)
        if len(edges) != 1:
            break
        edge = edges[0]
        if edge.src != previous or edge.channel is not EdgeChannel.NORMAL or edge.dst != block:
            break
        if (
            edge.guard_spec is not None
            or edge.guard_var is not None
            or edge.guard_polarity is not None
        ):
            break
        if cfg.preds(block) != edges or cfg.get_block(block).stmts != (st.stmt_id,):
            break
        result[st.stmt_id] = i
        previous = block
    return result


def position(ctx, unit, st):
    require(st is not None and st.stmt_id in ctx.by_stmt)
    host, actual = ctx.by_stmt[st.stmt_id]
    require(host is unit and actual is st and st.stmt_id not in unit.compiler_only_dispatch_ids)
    if not hasattr(ctx, "demand_order"):
        ctx.demand_order = {}
    if unit.scope_id not in ctx.demand_order:
        try:
            ctx.demand_order[unit.scope_id] = _linear(ctx, unit)
        except KeyError as error:
            raise Refused from error
    offset = ctx.demand_order[unit.scope_id].get(st.stmt_id)
    require(offset is not None and unit.stmts[offset] is st)
    return offset


def before(ctx, unit, producer, consumer):
    require(position(ctx, unit, producer) < position(ctx, unit, consumer))


def expression(ctx, unit, expr, key, consumer):
    """Check each operand on the emitted path against its original source span."""
    if isinstance(expr, ast.Name) and expr.id == key:
        return
    st = ctx.single(unit, key)
    before(ctx, unit, st, consumer)
    require(_span(st) == _span(expr) and ctx.statement(unit, _span(expr), type(st)) is st)
    require(getattr(st, "target", None) == key and key.startswith(("$tmp_", "$ir_")))
    if isinstance(expr, ast.Name):
        require(isinstance(st, ir.IRCopyVar) and not st.may_read_unbound and st.source == expr.id)
    elif isinstance(expr, ast.Constant):
        require(isinstance(st, ir.IRAssignConst))
        require(type(st.lit_val) is type(expr.value) and st.lit_val == expr.value)
    elif isinstance(expr, (ast.Tuple, ast.Dict)):
        require(isinstance(st, ir.IRAllocObj))
    elif isinstance(expr, ast.Attribute):
        require(isinstance(st, ir.IRLoadAttr) and st.attr_name == expr.attr)
        expression(ctx, unit, expr.value, st.base_var, st)
    else:
        require(isinstance(expr, ast.Call) and isinstance(st, (ir.IRCallStmt, ops.IRSuperResolve)))


def _arguments(ctx, unit, st, node):
    require(len(node.args) == len(st.pos_args) and len(node.keywords) == len(st.kw_args))
    require(len(node.args) + len(node.keywords) <= 96)
    for expr, (name, star) in zip(node.args, st.pos_args, strict=True):
        require(star == isinstance(expr, ast.Starred))
        expression(ctx, unit, expr.value if star else expr, name, st)
    for kw, (label, name) in zip(node.keywords, st.kw_args, strict=True):
        require(kw.arg == label)
        expression(ctx, unit, kw.value, name, st)


def syntax(ctx, unit, st):
    clean(ctx, unit)
    return syntax_only(ctx, unit, st)


def syntax_only(ctx, unit, st):
    """Authenticate CFG and syntax. The caller must separately bind a real ingress."""
    signed(ctx, unit)
    require(
        isinstance(st, ir.IRCallStmt) and st.generator_body is None and st.subscript_delete is None
    )
    position(ctx, unit, st)
    require(ctx.statement(unit, _span(st), ir.IRCallStmt) is st)
    if not hasattr(ctx, "demand_calls"):
        ctx.demand_calls = {}
    if unit.scope_id not in ctx.demand_calls:
        tree = ck.source(ctx, unit)
        require(isinstance(tree, (ast.FunctionDef, ast.Module)))
        calls = defaultdict(list)
        for stmt in tree.body:
            if isinstance(stmt, (ast.Return, ast.Assign, ast.Expr, ast.AnnAssign)):
                for node in ast.walk(stmt):
                    if isinstance(node, ast.Call):
                        calls[_span(node)].append(node)
        ctx.demand_calls[unit.scope_id] = calls
    matches = ctx.demand_calls[unit.scope_id].get(_span(st), ())
    require(len(matches) == 1)
    node = matches[0]
    expression(ctx, unit, node.func, st.func_var, st)
    _arguments(ctx, unit, st, node)
    return node


def constraint(ctx, unit, st):
    """Recover the original native constraint, excluding scoped and synthetic calls."""
    clean(ctx, unit)
    require(st.stmt_id not in ctx.s._operator_sites)
    target = slot(ctx, ids.make_call_target_slot_desc(st.stmt_id))
    revision = ctx.s.settled_publication()
    require(revision is not None)
    if getattr(ctx, "demand_constraint_revision", None) is not revision:
        ctx.demand_constraint_revision = revision
        ctx.demand_constraints = defaultdict(list)
        ctx.demand_synthetic = set()
        for item in ctx.s._dynamic:
            if item.kind is ConstraintKind.CALL and item.synthetic_entry:
                ctx.demand_synthetic.add(item.stmt_id)
            if (
                item.kind is ConstraintKind.CALL
                and not item.synthetic_entry
                and not item.provenance_bit
            ):
                ctx.demand_constraints[item.scope_id, item.stmt_id].append(item)
    items = ctx.demand_constraints.get((unit.scope_id, st.stmt_id), ())
    require(len(items) == 1)
    item = items[0]
    require(item.src_slot == target and item.generator_body is None)
    require(ctx.s._frames.live(item) and not ctx.s._frames.conditional(item))
    require(item.pos_arg_slots == tuple((variable(ctx, unit, n), star) for n, star in st.pos_args))
    require(item.kw_arg_slots == tuple((key, variable(ctx, unit, n)) for key, n in st.kw_args))
    return item


def edge(ctx, unit, st, name):
    require(
        any(
            e.provenance == "Exact"
            and e.callee_qualname == name
            and e.caller_scope == unit.qualname
            and e.caller_module == unit.module_qualname
            and e.callsite_line == st.span.start_line
            for e in ctx.s._calls_by_stmt.get(st.stmt_id, ())
        )
    )
