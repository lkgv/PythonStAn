"""Follow explicit class arguments across a helper or a reduction tuple."""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_constructor_shape_v31 import Shapes
from pythonstan.tcb_core.gates.witness_constructor_source_v31 import (
    defaults,
    field,
    named,
)
from pythonstan.tcb_core.gates.witness_evidence_v31 import Step
from pythonstan.tcb_core.gates.witness_family_v31 import _first
from pythonstan.tcb_core.gates.witness_world_v31 import Member


@dataclass(frozen=True, slots=True)
class Route:
    cls: str
    channel: str
    steps: tuple[Step, ...]
    inputs: tuple = ()
    partial: tuple = ()

    def hop(self, site, op, label, *, channel=None):
        return replace(
            self, channel=channel or self.channel, steps=(*self.steps, Step(site, op, label))
        )


def declaration(index, cls, channel):
    root = index.w.definitions.get(cls)
    if root and cls in index.units:
        return Route(cls, channel, (Step(root[1].stmt_id, "named_class", cls),))


def _helper(index, u, node):
    ref = index.entry(u, node, index.functions)
    if not ref:
        return
    fn = index.units.get(ref[0])
    if fn is None or fn.kind is not ir.ScopeKind.FUNCTION:
        return
    if fn.parent_scope_id != index.mods[fn.module_qualname].scope_id:
        return
    tree = index.trees.get(fn.scope_id)
    if not isinstance(tree, ast.FunctionDef) or tree.decorator_list:
        return
    return Member(fn, "function", False), ref[1]


def _transfer(frame, member, values, keywords, *, bound):
    edges = frame.feed(member, values, keywords, bound=bound)
    if edges is None:
        return
    target = member.scope
    base = Shapes(frame.i, target)
    inputs = {
        key: base.hint(term) for key, term in defaults(frame.i.trees[target.scope_id]).items()
    }
    for _, key, term in edges:
        inputs[key] = frame.hint(term)
    return edges, tuple(sorted(inputs.items()))


def _direct_call(index, u, st, node):
    if not node.args and not node.keywords:
        return
    if arguments(st) is None:
        return
    values = (*node.args, *(kw.value for kw in node.keywords))
    classes = {
        i: ref for i, value in enumerate(values) if (ref := index.entry(u, value, index.classes))
    }
    if not classes:
        return
    callee = _helper(index, u, node.func)
    if not callee:
        return
    target, source = callee
    actuals = tuple((kw.arg, kw.value) for kw in node.keywords)
    checked = _transfer(Shapes(index, u), target, node.args, actuals, bound=False)
    if not checked:
        return
    return target, source, values, classes, checked


def _direct(index, bridge):
    for u, st, node in index.calls:
        direct = _direct_call(index, u, st, node)
        if not direct:
            continue
        target, source, values, classes, checked = direct
        edges, inputs = checked
        locations = (*(v for v, _ in st.pos_args), *(v for _, v in st.kw_args))
        for i, key, _ in edges:
            if i not in classes:
                continue
            if not index.operand(u, locations[i], values[i]):
                continue
            cls, site = classes[i]
            route = declaration(index, cls, "helper")
            if not route:
                continue
            route = route.hop(site, "class_argument", cls)
            route = route.hop(source, "ordinary_helper", target.scope.qualname)
            route = route.hop(st.stmt_id, "helper_call", target.scope.qualname)
            bridge[target.scope.scope_id, key].append(replace(route, inputs=inputs))


def _tuple(index, u, node):
    obj = index.find(u, node, ir.IRAllocObj)
    if obj and obj.alloc_kind == "tuple" and len(obj.elem_vars) == len(node.elts):
        return obj


def _packet_operands(index, u, result, ret):
    if not isinstance(result, ast.Tuple) or not 2 <= len(result.elts) <= 6:
        return
    func, packet = result.elts[:2]
    if not isinstance(packet, ast.Tuple) or any(isinstance(e, ast.Starred) for e in packet.elts):
        return
    outer = _tuple(index, u, result)
    args = _tuple(index, u, packet)
    if not outer or not args or outer.target != ret.value_var or outer.elem_vars[1] != args.target:
        return
    if not index.operand(u, outer.elem_vars[0], func):
        return
    return func, packet, args


def _packet(index, bridge, route, member, frame, result, ret):
    u = member.scope
    operands = _packet_operands(index, u, result, ret)
    if not operands:
        return
    func, packet, args = operands
    callee = _helper(index, u, func)
    if not callee:
        return
    target, source = callee
    checked = _transfer(frame, target, packet.elts, (), bound=False)
    if not checked:
        return
    edges, inputs = checked
    for i, key, value in edges:
        if not field(value, "__class__") or not named(value.value, _first(u)):
            continue
        load = index.find(u, value, ir.IRLoadAttr)
        if not load or load.base_var != _first(u) or load.attr_name != "__class__":
            continue
        if args.elem_vars[i] != load.target:
            continue
        way = route.hop(load.stmt_id, "runtime_class", route.cls)
        way = way.hop(ret.stmt_id, "reduction_packet", u.qualname)
        way = way.hop(source, "restore_helper", target.scope.qualname)
        bridge[target.scope.scope_id, key].append(replace(way, inputs=inputs))


def _super_call(index, u, result, ret):
    if not field(result.func, "__reduce__"):
        return
    base = result.func.value
    if not (
        isinstance(base, ast.Call)
        and named(base.func, "super")
        and not base.args
        and not base.keywords
    ):
        return
    if not index.builtin(u, "super"):
        return
    call = index.find(u, result, ir.IRCallStmt)
    if (
        not call
        or call.stmt_id not in index.sites
        or arguments(call) is None
        or call.target != ret.value_var
    ):
        return
    return call


def _parent_call(index, route, owner, frame, result):
    parent = index.chain.member(route.cls, "__reduce__", after=owner)
    if not parent or parent.binding != "method" or parent.scope.qualname not in index.units:
        return
    values = tuple((kw.arg, kw.value) for kw in result.keywords)
    later = _transfer(frame, parent, result.args, values, bound=True)
    if not later:
        return
    return parent, later[1]


def _reduce(index, bridge, route, member, inputs, seen):
    u = member.scope
    if u.scope_id in seen or len(seen) >= 5 or member != index.method(u):
        return
    owner = index.owned.get(u.scope_id)
    if not owner:
        return
    frame = Shapes(index, u, inputs)
    for result, ret in index.returns.get(u.scope_id, ()):
        if not isinstance(result, ast.Call):
            _packet(index, bridge, route, member, frame, result, ret)
            continue
        call = _super_call(index, u, result, ret)
        if not call:
            continue
        delegation = _parent_call(index, route, owner, frame, result)
        if not delegation:
            continue
        parent, values = delegation
        via = route.hop(call.stmt_id, "super_reduce", parent.scope.qualname, channel="delegated")
        _reduce(index, bridge, via, parent, values, (*seen, u.scope_id))


def _reducer(index, cls):
    unit = index.units.get(cls)
    if not unit or "__reduce__" not in unit.local_vars:
        return
    if index.chain.member(cls, "__reduce_ex__"):
        return
    target = index.chain.member(cls, "__reduce__")
    if not target or target.binding != "method" or target.scope.parent_scope_id != unit.scope_id:
        return
    if target.scope.qualname not in index.units or not bind(target, None, None, ((), ())):
        return
    return target


def helpers(index):
    result = defaultdict(list)
    _direct(index, result)
    for cls in sorted(index.classes.values()):
        target = _reducer(index, cls)
        if not target:
            continue
        route = declaration(index, cls, "packet")
        if not route:
            continue
        frame = Shapes(index, target.scope)
        inputs = tuple(
            (k, frame.hint(n)) for k, n in defaults(index.trees[target.scope.scope_id]).items()
        )
        _reduce(index, result, route, target, inputs, ())
    return {key: tuple(values) for key, values in result.items() if len(values) <= 32}


def _seen(trail, scope, node):
    return any(uid == scope and prior is node for uid, prior in trail)


class Flow:
    def __init__(self, index, providers):
        self.i = index
        self.w = index.w
        self.providers = providers
        self.bridge = helpers(index)

    def resolve(self, u, n, trail=()):
        if u.qualname not in self.i.units or len(trail) >= 8:
            return
        if _seen(trail, u.scope_id, n):
            return
        if not self.i.valid(u, n):
            return
        nxt = (*trail, (u.scope_id, n))
        if isinstance(n, ast.Name):
            yield from self._name(u, n, nxt)
        elif isinstance(n, ast.Attribute):
            yield from self._attribute(u, n, nxt)
        elif isinstance(n, ast.Call):
            yield from self._factory(u, n, nxt)
        elif isinstance(n, (ast.IfExp, ast.BoolOp)):
            branches = n.values if isinstance(n, ast.BoolOp) else (n.body, n.orelse)
            for branch in branches:
                yield from self.resolve(u, branch, nxt)

    def _name(self, u, n, trail):
        i = self.i
        owner = i.scope(u, n.id)
        if not owner:
            return
        if ref := i.entry(u, n, i.classes):
            if route := declaration(i, ref[0], "direct"):
                yield route.hop(ref[1], "class_name", ref[0])
            return
        assigned = i.assignment(owner, n.id, n if u is owner else None)
        if assigned:
            rhs, sid = assigned
            for alt in self.resolve(owner, rhs, trail):
                tag = "local" if u is owner else "capture"
                yield alt.hop(
                    sid,
                    tag,
                    owner.qualname,
                    channel=tag if alt.channel in ("direct", "constant") else None,
                )
            return
        if self.w.binding.get((owner.scope_id, n.id)):
            return
        yield from self._formal(owner, n, trail)

    def _formal(self, owner, n, trail):
        i = self.i
        if default := defaults(i.trees.get(owner.scope_id)).get(n.id):
            parent = self.w.units.get(owner.parent_scope_id)
            if parent:
                for route in self.resolve(parent, default, trail):
                    yield replace(route, channel="default")
        m = i.method(owner)
        if (
            n.id == _first(owner)
            and m
            and m.binding == "classmethod"
            and (route := declaration(i, i.owned[owner.scope_id], "classmethod"))
        ):
            yield route
        yield from self.bridge.get((owner.scope_id, n.id), ())

    def _receiver(self, u, value):
        if isinstance(value, ast.Name):
            owner = self.i.scope(u, value.id)
            if owner and _first(owner) == value.id and (method := self.i.method(owner)):
                return self.i.owned[owner.scope_id], method

    def _installed(self, cls, writes, trail):
        if len(writes) == 1 and writes[0][0].qualname.endswith(".__init__"):
            provider, op, rhs = writes[0]
            for alt in self.resolve(provider, rhs, trail):
                yield alt.hop(op.stmt_id, "store_class", cls, channel="installed")

    def _attribute(self, u, n, trail):
        i = self.i
        if ref := i.entry(u, n, i.classes):
            if route := declaration(i, ref[0], "direct"):
                yield route.hop(ref[1], "qualified_class", ref[0])
            return
        receiver = self._receiver(u, n.value)
        if receiver:
            cls, m = receiver
            if n.attr == "__class__" and m.binding == "method":
                if route := declaration(i, cls, "class_of_self"):
                    yield route
                return
            if m.binding != "classmethod":
                for c in i.chain.local_order(cls):
                    writes = i.fields.get((c, n.attr), ())
                    if writes:
                        yield from self._installed(c, writes, trail)
                        return
            for unit, rhs, sid in i.class_terms(cls, n.attr):
                for alt in self.resolve(unit, rhs, trail):
                    yield alt.hop(sid, "class_attribute", cls, channel="constant")
        yield from self.providers.routes(u, n.value, n.attr)

    def _builtin_type(self, u, n, call):
        i = self.i
        if named(n.func, "type") and i.builtin(u, "type") and len(n.args) == 1 and not n.keywords:
            m = i.method(u)
            if (
                m
                and m.binding == "method"
                and named(n.args[0], _first(u))
                and (route := declaration(i, i.owned[u.scope_id], "class_of_self"))
            ):
                yield route.hop(call.stmt_id, "builtin_type", route.cls)

    def _partial(self, u, n, call, trail):
        i = self.i
        imports = []
        if (
            n.args
            and not isinstance(n.args[0], ast.Starred)
            and i.external(u, n.func, imports) == "functools.partial"
        ):
            i.hops[call.stmt_id, "functools.partial"] = tuple(imports)
            for route in self.resolve(u, n.args[0], trail):
                way = route.hop(call.stmt_id, "partial", "functools.partial", channel="partial")
                yield replace(way, partial=(*route.partial, (u.scope_id, n, 1)))

    def _factory(self, u, n, trail):
        i = self.i
        call = i.find(u, n, ir.IRCallStmt)
        if not call or call.stmt_id not in i.sites:
            return
        yield from self._builtin_type(u, n, call)
        yield from self._partial(u, n, call, trail)
        helper = _helper(i, u, n.func)
        if not helper or arguments(call) is None:
            return
        fn = helper[0].scope
        kw = tuple((k.arg, k.value) for k in n.keywords)
        args = Shapes(i, u).feed(helper[0], n.args, kw, bound=False)
        if args is None:
            return
        actuals = {name: value for _, name, value in args}
        for result, ret in i.returns.get(fn.scope_id, ()):
            if not isinstance(result, (ast.Name, ast.Attribute)):
                continue
            for alt in self._returned(u, fn, result, actuals, trail):
                alt = alt.hop(helper[1], "factory_binding", fn.qualname)
                way = alt.hop(ret.stmt_id, "class_return", fn.qualname, channel="factory_return")
                yield way.hop(call.stmt_id, "ordinary_factory", fn.qualname)

    def _returned(self, caller, fn, value, actuals, trail):
        """A factory's result must come from this invocation, including defaults."""
        sig = fn.param_sig
        names = (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)
        copies = []
        owner = fn
        for _ in range(5):
            if not isinstance(value, ast.Name) or self.i.scope(fn, value.id) is not fn:
                break
            row = self.i.assignment(fn, value.id, value)
            if row:
                value, site = row
                copies.append(site)
                continue
            if value.id not in names or self.w.binding.get((fn.scope_id, value.id)):
                return
            if value.id in actuals:
                owner, value = caller, actuals[value.id]
            else:
                owner = self.w.units.get(fn.parent_scope_id)
                value = defaults(self.i.trees[fn.scope_id]).get(value.id)
                if not owner:
                    return
            break
        else:
            return
        if not isinstance(value, (ast.Attribute, ast.Name)):
            return
        for route in self.resolve(owner, value, trail):
            for site in reversed(copies):
                route = route.hop(site, "returned_alias", fn.qualname)
            yield route
