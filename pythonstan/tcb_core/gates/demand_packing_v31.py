"""Native call binding for one physical activation and its proven packs.

The ordinary solver stores an open aggregate at a variadic parameter.
Recover a residual tail only from the actual incoming BindingPlan. A fresh
literal instead uses the native ExpansionProof path. Neither route reads
a union of argument lists, synthesizes a placeholder or changes the heap.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import demand_sites_v31 as sites
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import require
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
    CallArguments,
    ExpansionProof,
    KeywordExpansion,
    StarredArgument,
)
from pythonstan.tcb_core.global_base.constraint_builder import encode_tuple_index_key
from pythonstan.tcb_core.lattice import intern_table as ids

_KINDS = MappingProxyType(
    {
        type(None): ids.AtomKind.CONST_NONE,
        int: ids.AtomKind.CONST_INT,
        bool: ids.AtomKind.CONST_BOOL,
        str: ids.AtomKind.CONST_STR,
        bytes: ids.AtomKind.CONST_BYTES,
    }
)


@dataclass(frozen=True, slots=True)
class Activation:
    """The residuals and original producer IDs of precisely one applied plan."""

    target: ir.IRScopeUnit
    ingress: ir.IRCallStmt
    plan: BindingPlan
    revision: object

    def current(self, ctx, unit):
        require(self.target is unit and self.revision is ctx.s.settled_publication())
        require(self.revision is not None and self.ingress.stmt_id in ctx.by_stmt)
        require(ctx.by_stmt[self.ingress.stmt_id][1] is self.ingress)


def _constant(ctx, unit, raw, expr, watch):
    op = ctx.single(unit, raw)
    require(isinstance(expr, ast.Constant) and isinstance(op, ir.IRAssignConst))
    require(_span(expr) == _span(op) and ctx.statement(unit, _span(expr), ir.IRAssignConst) is op)
    require(type(expr.value) is type(op.lit_val) and expr.value == op.lit_val)
    key = sites.variable(ctx, unit, raw)
    ident = sites.atom(ctx, key, watch)
    value = ctx.slots.get_atom(ident)
    require(value.kind is _KINDS.get(type(expr.value)))
    require(type(value.const_val) is type(expr.value) and value.const_val == expr.value)
    return BoundArgument(watch[key], (key,))


def _defaults(ctx, target, watch):
    fn = sites.function(ctx, target)
    owner = ctx.s._scopes[target.parent_scope_id]
    args = fn.args
    regular = args.posonlyargs + args.args
    terms = zip(regular[len(regular) - len(args.defaults) :], args.defaults, strict=True)
    named = zip(args.kwonlyargs, args.kw_defaults, strict=True)
    declarations = {arg.arg: val for arg, val in (*terms, *named) if val is not None}
    sources = dict(target.param_sig.default_init_vars)
    require(sources.keys() == declarations.keys())
    return {
        raw: _constant(ctx, owner, raw, declarations[name], watch) for name, raw in sources.items()
    }


def current(ctx, unit, key, activation, watch):
    """Select a named actual by its own binding, preserving producer scope."""
    require(activation)
    activation.current(ctx, unit)
    require(not ctx.writers.get((unit.scope_id, key)))
    require(key not in unit.free_vars | unit.cell_vars)
    arg = dict(activation.plan.named).get(key)
    require(arg and arg.producers and len(arg.value.v_exact) == 1 and not arg.value.v_heur)
    live = sites.read(ctx, sites.variable(ctx, unit, key), watch)
    sites.parameter_ports(ctx, live)
    require(arg.value.v_exact.issubset(live.v_exact))
    return arg


def _ordinary(ctx, unit, raw, op, activation, watch):
    key = sites.variable(ctx, unit, raw)
    if ctx.slots.get_slot(key).kind is ids.SlotKind.PARAM:
        return current(ctx, unit, raw, activation, watch)
    writer = ctx.single(unit, raw)
    sites.before(ctx, unit, writer, op)
    ident = sites.atom(ctx, key, watch, closed=False)
    actual = ctx.slots.get_atom(ident)
    if isinstance(writer, ir.IRCallStmt):
        # An ordinary object may have the constructor's extension port. The
        # constructor and its receiver identity are checked again at dispatch.
        require(actual.kind is ids.AtomKind.INSTANCE and actual.alloc_stmt_id == writer.stmt_id)
        require(sites.atom(ctx, ctx.anchor(writer), watch, closed=False) == ident)
        sites.edge(ctx, unit, writer, actual.class_qualname)
        sites.allocation_ports(ctx, watch[key], writer.stmt_id)
        sites.allocation_ports(ctx, watch[ctx.anchor(writer)], writer.stmt_id)
    else:
        require(isinstance(writer, ir.IRAssignConst) and not watch[key].omega_open)
        require(actual.kind is _KINDS.get(type(writer.lit_val)))
        require(
            type(writer.lit_val) is type(actual.const_val) and actual.const_val == writer.lit_val
        )
    return BoundArgument(watch[key], (key,))


def _sole_use(ctx, unit, raw, call):
    require(raw in unit.local_vars and raw not in unit.cell_vars | unit.free_vars)
    uses = ctx.uses.get((unit.scope_id, raw), ())
    require(len(uses) == 1 and uses[0] is call)
    if not raw.startswith("$"):
        # A source-level use in a nested body, an alias, a deletion, or a
        # second expansion all defeat this intentionally linear proof.
        require(unit.kind is ir.ScopeKind.FUNCTION)
        node = sites.function(ctx, unit)
        loads = [n for n in ast.walk(node) if isinstance(n, ast.Name) and n.id == raw]
        require(sum(isinstance(n.ctx, ast.Load) for n in loads) == 1)
        require(not any(isinstance(n.ctx, ast.Del) for n in loads))


def _forward(ctx, unit, call, raw, capture, activation, watch):
    require(activation and capture and capture[0] == raw)
    activation.current(ctx, unit)
    require(not ctx.writers.get((unit.scope_id, raw)))
    key = sites.variable(ctx, unit, raw)
    value = sites.read(ctx, key, watch)
    sites.parameter_ports(ctx, value)
    require(
        not value.v_exact
        and any(
            ctx.slots.get_port(port).kind is ids.OpenPortKind.EXT_OPEN_TOP
            and ctx.slots.get_port(port).site_stmt_id == activation.ingress.stmt_id
            for port in value.omega_open
        )
    )
    return ExpansionProof(capture[1], (key, *activation.plan.shape_producers))


def _literal(ctx, unit, expr, raw, call):
    source = ctx.single(unit, raw)
    require(isinstance(source, ir.IRAllocObj) and source.target == raw)
    sites.before(ctx, unit, source, call)
    if isinstance(expr, ast.Name):
        require(expr.id == raw)
        terms = [
            st.value
            for st in sites.function(ctx, unit).body
            if isinstance(st, ast.Assign)
            and len(st.targets) == 1
            and isinstance(st.targets[0], ast.Name)
            and st.targets[0].id == raw
        ]
        require(len(terms) == 1)
        expr = terms[0]
    require(_span(expr) == _span(source))
    require(ctx.statement(unit, _span(expr), ir.IRAllocObj) is source)
    return expr, source


def _keys(ctx, unit, expr, source, watch):
    require(isinstance(expr, ast.Dict) and source.alloc_kind == "dict")
    require(len(expr.keys) == len(source.key_vars) == len(source.elem_vars))
    names = []
    producers = []
    for node, key in zip(expr.keys, source.key_vars, strict=True):
        require(isinstance(node, ast.Constant) and type(node.value) is str)
        sites.expression(ctx, unit, node, key, source)
        producers.extend(_constant(ctx, unit, key, node, watch).producers)
        names.append(node.value)
    require(len(set(names)) == len(names))
    return names, producers


def _elements(ctx, unit, source, nodes, activation, watch):
    require(len(nodes) == len(source.elem_vars) <= 96)
    result = []
    for node, key in zip(nodes, source.elem_vars, strict=True):
        require(isinstance(node, (ast.Name, ast.Constant)))
        sites.expression(ctx, unit, node, key, source)
        arg = _ordinary(ctx, unit, key, source, activation, watch)
        require(not arg.is_open)
        result.append(arg)
    return tuple(result)


def _heap(ctx, owner, keys, values, watch):
    producers, tokens = [], set()
    for descriptor, value in zip(keys, values, strict=True):
        item = sites.slot(ctx, descriptor)
        require(sites.read(ctx, item, watch) == value.value)
        producers.extend((*value.producers, item))
        tokens.update(value.value.v_exact)
    wildcard = ids.SlotDescriptor(ids.SlotKind.FIELD_ANY, owner, "*")
    if tokens or wildcard in ctx.slots._slot_map:
        key = sites.slot(ctx, wildcard)
        row = sites.read(ctx, key, watch)
        require(not row.omega_open and set(row.v_exact) == tokens)
        producers.append(key)
    return tuple(producers)


def _expansion(ctx, unit, raw, expr, call, kind, activation, watch):
    _sole_use(ctx, unit, raw, call)
    sig = unit.param_sig
    if sig and raw in (sig.vararg_name, sig.kwarg_name):
        require(activation)
        capture = activation.plan.varargs if kind == "tuple" else activation.plan.kwargs
        return None, _forward(ctx, unit, call, raw, capture, activation, watch)
    expr, source = _literal(ctx, unit, expr, raw, call)
    key = sites.variable(ctx, unit, raw)
    ident = sites.atom(ctx, key, watch)
    owner = ctx.slots.get_atom(ident)
    require(owner.kind is ids.AtomKind.INSTANCE and owner.class_qualname == "builtins." + kind)
    require(owner.alloc_stmt_id == source.stmt_id and source.alloc_kind == kind)
    if kind == "tuple":
        require(isinstance(expr, ast.Tuple) and not source.key_vars)
        values = _elements(ctx, unit, source, expr.elts, activation, watch)
        indices = tuple(sites.variable(ctx, unit, v) for v in source.elem_vars)
        require(ctx.s._tuple_layouts.get(ident) == indices)
        fields = [
            ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, ident, encode_tuple_index_key(i))
            for i in range(len(indices))
        ]
        evidence = _heap(ctx, ident, fields, values, watch)
        return ident, ExpansionProof(values, (key, *evidence))
    names, sources = _keys(ctx, unit, expr, source, watch)
    values = _elements(ctx, unit, source, expr.values, activation, watch)
    fields = [ids.SlotDescriptor(ids.SlotKind.FIELD_CONST, ident, repr(k)) for k in names]
    evidence = _heap(ctx, ident, fields, values, watch)
    return ident, ExpansionProof(tuple(zip(names, values, strict=True)), (key, *sources, *evidence))


class Operands:
    def __init__(self, ctx, unit, call, activation, watch):
        self.context = (ctx, unit, call, activation, watch)
        self.forwarded = False
        self.producers = []
        self.tuples = {}
        self.mappings = {}

    def argument(self, raw):
        ctx, unit, call, activation, watch = self.context
        arg = _ordinary(ctx, unit, raw, call, activation, watch)
        key = sites.variable(ctx, unit, raw)
        self.forwarded |= ctx.slots.get_slot(key).kind is ids.SlotKind.PARAM
        return arg

    def expansion(self, raw, expr, kind):
        ctx, unit, call, activation, watch = self.context
        ident, proof = _expansion(ctx, unit, raw, expr, call, kind, activation, watch)
        if ident is None:
            self.forwarded = True
        else:
            target = self.tuples if kind == "tuple" else self.mappings
            require(ident not in target)
            target[ident] = proof
        self.producers.extend(proof.producers)
        return proof.contents

    def arguments(self, call, node):
        pos = tuple(
            StarredArgument(self.expansion(raw, expr.value, "tuple"))
            if star
            else self.argument(raw)
            for (raw, star), expr in zip(call.pos_args, node.args, strict=True)
        )
        kw = tuple(
            KeywordExpansion(self.expansion(raw, expr.value, "dict"))
            if label is None
            else (label, self.argument(raw))
            for (label, raw), expr in zip(call.kw_args, node.keywords, strict=True)
        )
        return CallArguments(pos, kw, tuple(dict.fromkeys(self.producers)))


def bind(ctx, unit, call, target, receiver, watch, activation=None):
    """Check the native signature again on this activation's ordered operands."""
    if activation:
        activation.current(ctx, unit)
    node = sites.syntax(ctx, unit, call)
    item = sites.constraint(ctx, unit, call)
    defaults = _defaults(ctx, target, watch)
    operands = Operands(ctx, unit, call, activation, watch)
    args = operands.arguments(call, node)
    if operands.forwarded:
        plan = ctx.s._binder.bind_call_arguments(
            target.param_sig, args, defaults, bound_self=receiver
        )
    else:
        plan = ctx.s._binder.bind_constraint_call(
            item,
            target.param_sig,
            lambda key: sites.read(ctx, key, watch),
            defaults,
            bound_self=receiver,
            tuples=operands.tuples,
            mappings=operands.mappings,
        )
    require(isinstance(plan, BindingPlan))
    return Activation(target, call, plan, ctx.s.settled_publication())
