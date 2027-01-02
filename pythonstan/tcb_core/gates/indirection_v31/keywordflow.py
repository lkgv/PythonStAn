"""Conditional ** calls with keys witnessed independently of the destination.

An empty packet must have an origin in Python, such as {}, dict(), or a
fresh variadic argument constructed by binding this actual call. No
unresolved mapping is converted to an empty packet. No solver writes.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass, field

from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31 import (
    unpack_call,
    unpack_keywords,
    variadic_use,
)
from pythonstan.tcb_core.gates.indirection_v31.protocol_operand import _decl
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.indirection_v31.unpack_sequence import Packet, frame
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_routes_v31 import reason, signed_target
from pythonstan.tcb_core.gates.witness_table_v31 import var


def _one(values, why):
    rows = list(values)
    require(len(rows) == 1, why)
    return rows[0]


def _text(n):
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
        return n.value.id + "." + n.attr
    return None


def _literal(n):
    require(
        isinstance(n, ast.Constant) and type(n.value) is str and n.value.isidentifier(),
        "key",
    )
    return n.value


def _bound(m):
    return m.binding in ("method", "classmethod", "property")


def _params(u):
    s = u.param_sig
    return (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params)


def _contains(node, key):
    return any(_text(n) == key for n in ast.walk(node))


def _values(fn):
    args = fn.args
    ordinary = (*args.posonlyargs, *args.args)
    return {
        n.arg: v
        for n, v in (
            *zip(ordinary[::-1], args.defaults[::-1], strict=False),
            *zip(args.kwonlyargs, args.kw_defaults, strict=True),
        )
        if v is not None
    }


def _direct_member(scanner, u, st, req, c):
    _, load, _, site, _ = req
    m = family._method(scanner.chain, site, c) if site else scanner.chain.member(c, load.attr_name)
    require(m and variadic_use._valid(scanner.w, m.scope), "method")
    variadic_use._body(scanner.w, m)
    return m


class _Fork(Exception):
    pass


@dataclass
class Frame:
    unit: object
    fn: ast.FunctionDef
    cls: str | None
    defaults: dict
    extras: frozenset
    inbound: dict
    fixed: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Arm:
    node: ast.If
    selected: bool


class Flow:
    """One coherent choice of activation, definitions and control arms."""

    def __init__(self, scanner, chosen):
        self.index = scanner
        self.w = scanner.w
        self.roots = scanner.roots
        self.stats = scanner.stats
        self.steps = []
        self.gaps = {
            "entry-path",
            "host-activation",
            "possible-receiver",
            "normal-bind",
        }
        self.chosen = chosen
        self.active = set()
        self.kinds = set()
        self.receivers = {}
        self.tests = {}
        self.nonnull = set()
        self.constraints = {}

    def pick(self, key, options):
        options = tuple(options)
        require(0 < len(options) <= 16, "alternatives")
        if len(options) == 1:
            return options[0]
        if key not in self.chosen:
            require(len(self.chosen) < 10, "choice-depth")
            raise _Fork(key, len(options))
        slot = self.chosen[key]
        require(slot < len(options), "choice-index")
        return options[slot]

    def add(self, st, action, label):
        host, op = self.w.layout[st.stmt_id]
        require(op is st and st.stmt_id not in host.compiler_only_dispatch_ids, "generated")
        require(len(self.steps) < 56, "trace-limit")
        step = Step(action, st.stmt_id, label)
        if step not in self.steps:
            self.steps.append(step)

    def at(self, f, n, kind, **keys):
        raw = self.index.at(f.unit, n)
        return _one(
            (
                st
                for st in raw
                if isinstance(st, kind) and all(getattr(st, k, None) == v for k, v in keys.items())
            ),
            "ir-" + getattr(kind, "__name__", "writer"),
        )

    def writer(self, f, n, raw, kind):
        st = self.at(f, n, kind, target=raw)
        require(st.stmt_id not in f.unit.compiler_only_dispatch_ids, "writer")
        return st

    def capture(self, f, n, raw, before):
        """Check the exact operand coordinate, even when the IR uses temporaries."""
        if isinstance(n, ast.Name) and n.id == raw:
            return
        st = _one(
            (
                op
                for op in self.index.at(f.unit, n)
                if getattr(op, "target", None) == raw and precedes(f.unit, op, before)
            ),
            "expression",
        )
        require(st.stmt_id not in f.unit.compiler_only_dispatch_ids, "generated-expression")
        if isinstance(n, ast.Name):
            require(isinstance(st, ir.IRCopyVar) and st.source == n.id, "copy")
        if isinstance(n, ast.Constant):
            require(
                isinstance(st, ir.IRAssignConst)
                and type(st.lit_val) is type(n.value)
                and st.lit_val == n.value,
                "literal",
            )
        if isinstance(n, ast.Attribute):
            require(isinstance(st, ir.IRLoadAttr) and n.attr == st.attr_name, "attribute")
            self.capture(f, n.value, st.base_var, st)

    def verify_call(self, f, expr, call):
        require(
            _span(expr) == _span(call) and not call.generator_body and not call.subscript_delete,
            "call-source",
        )
        require(
            len(expr.args) == len(call.pos_args) and len(expr.keywords) == len(call.kw_args),
            "argc",
        )
        require(not any(star for _, star in call.pos_args), "star")
        require(self.at(f, expr, ir.IRCallStmt) is call, "call-site")
        for n, (raw, _) in zip(expr.args, call.pos_args, strict=True):
            self.capture(f, n, raw, call)
        for kw, (key, raw) in zip(expr.keywords, call.kw_args, strict=True):
            require(kw.arg == key, "keyword")
            self.capture(f, kw.value, raw, call)

    def start(self, u, cls, *, args=None, call=None, inbound=None, after=None):
        """Bind a host packet before considering its outgoing target."""
        fn = self.roots.bodies.get(u)
        require(
            isinstance(fn, ast.FunctionDef)
            and u.param_sig
            and len(self.w.keys.get(u.qualname, ())) == 1,
            "frame",
        )
        parent = self.w.units[u.parent_scope_id]
        m = frame(self.w, u)
        decl = _decl(parent, u)
        defaults = _values(fn)
        sig = u.param_sig
        require(set(defaults) == {k for k, _ in sig.default_init_vars}, "default-match")
        if parent.kind is ir.ScopeKind.CLASS:
            require(
                cls and parent.qualname in self.index.chain.local_order(cls),
                "frame-owner",
            )
            chosen = self.index.chain.member(cls, fn.name, after)
            require(chosen and chosen.scope is u, "frame-method")
        if args is None:
            omitted = bool(defaults) and self.pick(("defaults", u.scope_id), (True, False))
            pos = (*sig.posonly_params, *sig.pos_or_kw_params)[int(_bound(m)) :]
            a = tuple(v for v in pos if not omitted or v not in defaults)
            k = tuple((v, v) for v in sig.kwonly_params if not omitted or v not in defaults)
            args = a, k
        self.stats["entry_binds"] += 1
        plan = bind(m, call, None, args, bound=_bound(m))
        require(plan is not None, "entry-arity")
        assigned = {name for _, name in plan[1]}
        defs = {key: x for key, x in defaults.items() if key not in assigned}
        extras = frozenset(
            k for k, _ in args[1] if k not in (*sig.pos_or_kw_params, *sig.kwonly_params)
        )
        require(not extras or sig.kwarg_name, "unbound-keys")
        self.add(decl, "packet-entry", u.qualname)
        if defs:
            self.add(decl, "defaults", repr(tuple(sorted(defs))))
        result = Frame(u, fn, cls, defs, extras, inbound or {})
        if call is not None:
            source, actual = self.w.layout[call.stmt_id]
            require(actual is call, "activation-site")
            explicit = {v for v, _ in call.pos_args} | {v for k, v in call.kw_args if k is not None}
            for raw, name in plan[1]:
                if raw not in explicit:
                    continue
                op = self.w.single(source, raw)
                if isinstance(op, ir.IRAssignConst):
                    require(precedes(source, op, call), "conditional-value-order")
                    node = self.roots.expression(source, op, ast.Constant)
                    require(
                        node and type(node.value) is type(op.lit_val) and node.value == op.lit_val,
                        "literal-input",
                    )
                    # An isolated write in an alternate arm is not an actual.
                    require(
                        _span(call)[:2] <= _span(op)[:2] and _span(op)[2:] <= _span(call)[2:],
                        "conditional-literal",
                    )
                    result.fixed[name] = op.lit_val
                    self.add(op, "literal-input", name)
        return result

    def default_value(self, f, key):
        value = f.defaults[key]
        parent = self.w.units[f.unit.parent_scope_id]
        raw = dict(f.unit.param_sig.default_init_vars)[key]
        op = self.w.single(parent, raw)
        require(
            isinstance(value, ast.Constant)
            and isinstance(op, ir.IRAssignConst)
            and _span(value) == _span(op)
            and type(op.lit_val) is type(value.value)
            and value.value == op.lit_val
            and precedes(parent, op, _decl(parent, f.unit)),
            "literal-default",
        )
        self.add(op, "literal-default", key)
        return value.value

    def prior(self, f, expr):
        if expr is None:
            return f.fn.body
        result = []
        parents = self.index.parents(f.unit, f.fn)
        for parent, child in unpack_keywords._ancestors(f.fn, expr, parents):
            if isinstance(parent, ast.If) and child in [*parent.body, *parent.orelse]:
                block = parent.body if child in parent.body else parent.orelse
                result.append(Arm(parent, child in parent.body))
                result.extend(block[: block.index(child)])
            else:
                result.extend(unpack_keywords._earlier(parent, child))
        return result

    def reachable(self, f, expr):
        # A compound expression such as **dict(a=1) may not read any
        # previously bound mapping. It still has to be on a coherent arm.
        self.apply(f, self.prior(f, expr), object(), None)

    def literal_map(self, f, expr, op):
        require(
            isinstance(op, ir.IRAllocObj) and op.alloc_kind == "dict" and _span(op) == _span(expr),
            "literal-ir",
        )
        require(len(op.elem_vars) == len(op.key_vars) == len(expr.keys) <= 32, "dict-size")
        keys = []
        for key, value, raw, actual in zip(
            expr.keys, expr.values, op.key_vars, op.elem_vars, strict=True
        ):
            label = _literal(key)
            self.capture(f, key, raw, op)
            self.capture(f, value, actual, op)
            keys.append(label)
        require(len(set(keys)) == len(keys), "duplicate-literal")
        self.add(op, "dict-literal", repr(tuple(keys)))
        self.kinds.add("local")
        return frozenset(keys)

    def builtin(self, f, expr, call, current):
        u = f.unit
        module = _one(self.w.keys[u.module_qualname], "module")
        require("dict" not in u.local_vars | u.free_vars | module.local_vars, "dict-shadow")
        self.capture(f, expr.func, call.func_var, call)
        if call.func_var != "dict":
            source = self.writer(f, expr.func, call.func_var, ir.IRCopyVar)
            self.add(source, "dict-operator", "dict")
        require(
            "dict" not in self.w.lens.imports.get(module.qualname, {})
            and not self.w.binding.get((module.scope_id, "dict")),
            "dict-alias",
        )
        require(
            not any(
                isinstance(x, ir.IRImportStmt) and x.imported_symbol == "*" for x in module.stmts
            ),
            "star-import",
        )
        require(len(expr.args) <= 1, "dict-args")
        lower = frozenset()
        if expr.args:
            lower = self.value(f, expr.args[0], call.pos_args[0][0], call, current)
        upper = set()
        for kw, (label, raw) in zip(expr.keywords, call.kw_args, strict=True):
            more = self.value(f, kw.value, raw, call, current) if label is None else {label}
            require(upper.isdisjoint(more), "duplicate-update")
            upper.update(more)
        keys = lower | upper
        require(len(keys) <= 32, "key-limit")
        self.add(call, "dict-build", repr(tuple(sorted(keys))))
        self.kinds.add("local")
        return frozenset(keys)

    def value(self, f, expr, raw, before, current=None):
        text = _text(expr)
        if text:
            if isinstance(expr, ast.Attribute):
                load = self.writer(f, expr, raw, ir.IRLoadAttr)
                require(
                    precedes(f.unit, load, before)
                    and load.base_var == expr.value.id
                    and load.attr_name == expr.attr,
                    "field-read",
                )
                self.add(load, "dict-read", text)
            else:
                self.capture(f, expr, raw, before)
            if current and text == current[0]:
                require(current[1] is not None, "missing-current")
                return current[1]
            return self.trace(f, text, expr)
        if isinstance(expr, ast.Dict):
            op = self.writer(f, expr, raw, ir.IRAllocObj)
            require(op is before or precedes(f.unit, op, before), "allocation-order")
            return self.literal_map(f, expr, op)
        if isinstance(expr, ast.Call):
            op = self.writer(f, expr, raw, ir.IRCallStmt)
            require(op is before or precedes(f.unit, op, before), "provider-order")
            self.verify_call(f, expr, op)
            if isinstance(expr.func, ast.Name) and expr.func.id == "dict":
                return self.builtin(f, expr, op, current)
            if (
                isinstance(expr.func, ast.Attribute)
                and expr.func.attr == "copy"
                and not expr.args
                and not expr.keywords
            ):
                attr = self.writer(f, expr.func, op.func_var, ir.IRLoadAttr)
                require(attr.attr_name == "copy" and precedes(f.unit, attr, op), "copy")
                v = self.value(f, expr.func.value, attr.base_var, attr, current)
                self.add(op, "dict-copy", "copy")
                return v
            return self.provider(f, expr, op, current)
        if isinstance(expr, ast.BoolOp) and isinstance(expr.op, ast.Or) and len(expr.values) == 2:
            first, second = expr.values
            require(
                isinstance(first, ast.Name)
                and first.id in f.defaults
                and not self.w.binding.get((f.unit.scope_id, first.id)),
                "open-or",
            )
            require(not self.default_value(f, first.id), "truthy-default")
            require(isinstance(second, ast.Dict), "fallback")
            wrapper = self.writer(f, expr, raw, (ir.IRCallStmt, ir.IRCopyVar))
            if isinstance(wrapper, ir.IRCopyVar):
                jump = self.at(f, expr, ir.IRJumpCond)
                guard = self.w.single(f.unit, jump.cond_var)
                for _ in range(2):
                    require(
                        isinstance(guard, ir_ops.IRUnaryOp)
                        and guard.op.name == "NOT"
                        and precedes(f.unit, guard, jump),
                        "bool-condition",
                    )
                    root = guard.operand_var
                    guard = self.w.single(f.unit, root)
                require(
                    root == wrapper.source
                    and precedes(f.unit, wrapper, before)
                    and precedes(f.unit, jump, wrapper),
                    "fallback-order",
                )
                self.capture(f, first, root, jump)
                earlier = self.writer(f, first, root, ir.IRCopyVar)
                lower = self.writer(f, second, root, ir.IRAllocObj)
                writes = self.w.binding.get((f.unit.scope_id, root), ())
                require(
                    len(writes) == 2
                    and earlier in writes
                    and lower in writes
                    and precedes(f.unit, jump, lower),
                    "fallback-writers",
                )
                self.add(jump, "packet-arm", "false")
                self.add(wrapper, "default-fallback", first.id)
                return self.value(f, second, root, wrapper, current)
            require(
                wrapper.func_var == "$opaque_BoolOp"
                and len(wrapper.pos_args) == 2
                and wrapper.pos_args[0] == (first.id, False),
                "or-ir",
            )
            self.add(wrapper, "default-fallback", first.id)
            return self.value(f, second, wrapper.pos_args[1][0], wrapper, current)
        raise Refused("opaque-mapping")

    def _compound_truth(self, f, cond, key, shape, before):
        test = isinstance(cond.op, ast.Or)
        for part in cond.values:
            x = self.truth(f, part, key, shape, before)
            if x is None:
                return None
            if x is test:
                return test
        return not test

    def truth(self, f, cond, key, shape, before):
        if isinstance(cond, ast.Constant):
            return bool(cond.value)
        if _text(cond) == key:
            require(shape is not None, "unbound-test")
            return bool(shape)
        if isinstance(cond, ast.UnaryOp) and isinstance(cond.op, ast.Not):
            result = self.truth(f, cond.operand, key, shape, before)
            return None if result is None else not result
        if isinstance(cond, ast.BoolOp):
            return self._compound_truth(f, cond, key, shape, before)
        if isinstance(cond, ast.Compare) and len(cond.ops) == 1:
            op = cond.ops[0]
            arg = cond.comparators[0]
            if isinstance(op, (ast.In, ast.NotIn)) and _text(arg) == key:
                require(shape is not None, "membership")
                return (_literal(cond.left) in shape) is isinstance(op, ast.In)
            if (
                isinstance(arg, ast.Constant)
                and arg.value is None
                and isinstance(op, (ast.Is, ast.IsNot))
            ):
                if (f.unit.scope_id, _text(cond.left)) in self.nonnull:
                    return isinstance(op, ast.IsNot)
                val = self.scalar(f, cond.left, before)
                if val is not ...:
                    return (val is None) is isinstance(op, ast.Is)
        val = self.scalar(f, cond, before)
        return None if val is ... else bool(val)

    def scalar(self, f, node, before):
        if isinstance(node, ast.Constant):
            return node.value
        if not isinstance(node, ast.Name):
            return ...
        raw = node.id
        writes = [
            s
            for s in self.w.binding.get((f.unit.scope_id, raw), ())
            if _span(s)[:2] < _span(before)[:2]
        ]
        if not writes and raw in f.fixed:
            return f.fixed[raw]
        if not writes and raw in f.defaults and isinstance(f.defaults[raw], ast.Constant):
            return self.default_value(f, raw)
        if len(writes) == 1 and isinstance(writes[0], ir.IRAssignConst):
            source = self.roots.expression(f.unit, writes[0], ast.Constant)
            p = self.index.parents(f.unit, f.fn).get(source)
            require(
                isinstance(p, ast.Assign) and p in f.fn.body and _span(p)[:2] < _span(before)[:2],
                "conditional-scalar",
            )
            return writes[0].lit_val
        return ...

    def assume(self, f, cond, key, selected):
        """A stable input cannot simultaneously be None and truthy."""
        if isinstance(cond, ast.UnaryOp) and isinstance(cond.op, ast.Not):
            return self.assume(f, cond.operand, key, not selected)
        if isinstance(cond, ast.BoolOp):
            if selected is isinstance(cond.op, ast.And):
                for child in cond.values:
                    self.assume(f, child, key, selected)
            return
        if isinstance(cond, ast.Name):
            name = cond.id
            allowed = 4 if selected else 3
        elif (
            isinstance(cond, ast.Compare)
            and len(cond.ops) == 1
            and isinstance(cond.left, ast.Name)
            and isinstance(cond.ops[0], (ast.Is, ast.IsNot))
            and isinstance(cond.comparators[0], ast.Constant)
            and cond.comparators[0].value is None
        ):
            name = cond.left.id
            allowed = 1 if selected is isinstance(cond.ops[0], ast.Is) else 6
        else:
            return
        if (
            name == key
            or name not in _params(f.unit)
            or self.w.binding.get((f.unit.scope_id, name))
        ):
            return
        # Bits encode None, other false values and true values.
        slot = f.unit.scope_id, name
        possible = self.constraints.get(slot, 7) & allowed
        if slot in self.nonnull:
            possible &= 6
        require(possible, "contradictory-test")
        self.constraints[slot] = possible

    def branch(self, f, node, key, shape, forced=None):
        cond = node.test
        branch = self.at(f, node, ir.IRJumpCond)
        answer = self.truth(f, cond, key, shape, node)
        if answer is None:
            require(not _contains(cond, key), "opaque-test")
            self.gaps.add("branch-value")
            form = cond
            invert = False
            while isinstance(form, ast.UnaryOp) and isinstance(form.op, ast.Not):
                invert = not invert
                form = form.operand
            if (
                isinstance(form, ast.Compare)
                and len(form.ops) == 1
                and isinstance(form.ops[0], ast.IsNot)
            ):
                invert = not invert
                form = ast.Compare(left=form.left, ops=[ast.Is()], comparators=form.comparators)
            stamp = f.unit.scope_id, ast.dump(form, include_attributes=False)
            if stamp in self.tests:
                answer = self.tests[stamp] ^ invert
            else:
                answer = forced if forced is not None else self.pick(("arm", *stamp), (False, True))
                self.tests[stamp] = answer ^ invert
        require(forced is None or answer is forced, "impossible-arm")
        self.assume(f, cond, key, answer)
        self.add(branch, "packet-arm", "true" if answer else "false")
        return answer

    def update(self, f, node, key, shape):
        require(shape is not None, "absent-map")
        if isinstance(node, ast.Assign):
            require(
                len(node.targets) == 1 and isinstance(node.targets[0], ast.Subscript),
                "store",
            )
            sub = node.targets[0]
            label = _literal(sub.slice)
            op = self.at(f, sub, ir.IRStoreSubscr)
            self.capture(f, sub.value, op.base_var, op)
            self.capture(f, sub.slice, op.index_var, op)
            self.capture(f, node.value, op.value_var, op)
            self.read_only(f, node.value, key, shape)
            self.add(op, "set-key", label)
            return shape | {label}
        expr = node.value
        attr = expr.func
        op = self.at(f, expr, ir.IRCallStmt)
        self.verify_call(f, expr, op)
        load = self.writer(f, attr, op.func_var, ir.IRLoadAttr)
        require(load.attr_name == attr.attr and precedes(f.unit, load, op), "edit-call")
        self.capture(f, attr.value, load.base_var, load)
        if attr.attr in ("pop", "setdefault"):
            require(1 <= len(expr.args) <= 2 and not expr.keywords, "edit-form")
            label = _literal(expr.args[0])
            if len(expr.args) == 2:
                self.read_only(f, expr.args[1], key, shape)
            self.add(op, "dict-" + attr.attr, label)
            if attr.attr == "pop":
                require(label in shape or len(expr.args) == 2, "failed-pop")
                return shape - {label}
            return shape | {label}
        require(attr.attr == "update" and len(expr.args) <= 1, "opaque-edit")
        for n in (*expr.args, *(kw.value for kw in expr.keywords)):
            self.read_only(f, n, key, shape)
        args = frozenset()
        if expr.args:
            args = self.value(f, expr.args[0], op.pos_args[0][0], op, (key, shape))
        added = set()
        for kw, (label, raw) in zip(expr.keywords, op.kw_args, strict=True):
            vals = self.value(f, kw.value, raw, op, (key, shape)) if label is None else {label}
            require(added.isdisjoint(vals), "update-duplicate")
            added.update(vals)
        self.add(op, "dict-update", repr(tuple(sorted(args | added))))
        return shape | args | added

    def read_only(self, f, node, key, shape):
        parents = self.index.parents(f.unit, f.fn)
        for n in ast.walk(node):
            if _text(n) != key:
                continue
            require(shape is not None and isinstance(n.ctx, ast.Load), "invalid-read")
            p = parents.get(n)
            if isinstance(p, ast.keyword) and p.arg is None:
                call = parents.get(p)
                require(
                    isinstance(call, ast.Call) and sum(k.arg is None for k in call.keywords) == 1,
                    "prior-packs",
                )
                require(
                    not any(k.arg in shape for k in call.keywords if k.arg),
                    "prior-duplicate",
                )
                continue
            if (
                isinstance(p, ast.Attribute)
                and p.value is n
                and p.attr in ("get", "items", "keys", "values", "copy")
            ):
                call = parents.get(p)
                require(
                    isinstance(call, ast.Call) and call.func is p and not call.keywords,
                    "noncall-read",
                )
                require(
                    (1 <= len(call.args) <= 2) if p.attr == "get" else not call.args,
                    "read-arity",
                )
                continue
            if isinstance(p, ast.Subscript) and p.value is n and isinstance(p.ctx, ast.Load):
                require(_literal(p.slice) in shape, "missing-key")
                continue
            if (
                isinstance(p, ast.Compare)
                and len(p.ops) == 1
                and isinstance(p.ops[0], (ast.In, ast.NotIn))
                and p.comparators[0] is n
            ):
                continue
            if isinstance(p, ast.If) and p.test is n:
                continue
            raise Refused("packet-escape")

    @staticmethod
    def _check_shadow(node, key):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            require(
                not any((a.asname or a.name.split(".")[0]) in (key, "*") for a in node.names),
                "import-shadow",
            )
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            require(node.name != key, "declaration-shadow")

    def apply(self, f, items, key, shape):
        for node in items:
            if isinstance(node, Arm):
                self.branch(f, node.node, key, shape, node.selected)
                continue
            require(
                not isinstance(node, (ast.Return, ast.Raise, ast.Continue, ast.Break)),
                "prior-exit",
            )
            if isinstance(node, ast.If):
                touched = _contains(node, key)
                exits = any(
                    isinstance(x, (ast.Return, ast.Raise, ast.Continue, ast.Break))
                    for x in ast.walk(node)
                )
                if touched or exits:
                    body = node.body if self.branch(f, node, key, shape) else node.orelse
                    shape = self.apply(f, body, key, shape)
                continue
            if not _contains(node, key):
                self._check_shadow(node, key)
                continue
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and _text(node.targets[0]) == key
            ):
                lhs = node.targets[0]
                if isinstance(lhs, ast.Attribute):
                    op = self.at(
                        f,
                        lhs,
                        ir.IRStoreAttr,
                        base_var=lhs.value.id,
                        attr_name=lhs.attr,
                    )
                    raw = op.value_var
                else:
                    op = _one(
                        (
                            s
                            for s in self.index.at(f.unit, node.value)
                            if getattr(s, "target", None) == key
                        ),
                        "source-assignment",
                    )
                    raw = key
                require(_text(node.value) is None, "mapping-alias")
                shape = self.value(f, node.value, raw, op, (key, shape))
                self.add(op, "packet-write", key)
            elif (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Subscript)
                and _text(node.targets[0].value) == key
            ):
                shape = self.update(f, node, key, shape)
                self.kinds.add("edit")
            elif (
                isinstance(node, (ast.Assign, ast.Expr))
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and _text(node.value.func.value) == key
                and node.value.func.attr in ("update", "setdefault", "pop")
            ):
                if isinstance(node, ast.Assign):
                    require(not any(_contains(t, key) for t in node.targets), "overwrite")
                shape = self.update(f, node, key, shape)
                self.kinds.add("edit")
            else:
                require(
                    not isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)),
                    "nested",
                )
                self.read_only(f, node, key, shape)
            require(shape is None or len(shape) <= 32, "key-limit")
        return shape

    def trace(self, f, key, expr):
        u = f.unit
        before = _span(expr) if expr is not None else ()
        marker = (u.scope_id, key, before)
        require(marker not in self.active and len(self.active) < 8, "cycle")
        self.active.add(marker)
        try:
            shape = None
            if key == u.param_sig.kwarg_name:
                require(
                    key in u.local_vars and key not in u.free_vars | u.cell_vars,
                    "closure-map",
                )
                self.add(_decl(self.w.units[u.parent_scope_id], u), "new-kwargs", key)
                shape = f.extras
                self.kinds.add("variadic")
            elif key in f.inbound:
                shape = f.inbound[key]
            elif (
                expr is not None
                and key.split(".")[0] not in u.local_vars | u.free_vars | u.cell_vars
                and not self.w.binding.get((u.scope_id, key.split(".")[0]))
            ):
                shape = self.module_map(f, key)
            elif "." in key and expr is not None:
                shape = self.field(f, key)
            elif key in _params(u) and not self.w.binding.get((u.scope_id, key)):
                raise Refused("unknown-formal")
            else:
                require(
                    expr is None or (key in u.local_vars and key not in u.free_vars | u.cell_vars),
                    "scope",
                )
            shape = self.apply(f, self.prior(f, expr), key, shape)
            require(shape is not None, "no-supplier")
            return shape
        finally:
            self.active.remove(marker)

    def module_map(self, f, key):
        base, _, tail = key.partition(".")
        module = _one(self.w.keys[f.unit.module_qualname], "module")
        alias = self.w.lens.imports.get(module.qualname, {}).get(base)
        if alias:
            st = _one(
                (
                    s
                    for s in module.stmts
                    if isinstance(s, ir.IRImportStmt) and s.target_var == base
                ),
                "module-import",
            )
            require(
                st.imported_symbol
                and st.imported_symbol != "*"
                and any(
                    isinstance(n, ast.ImportFrom)
                    and _span(n) == _span(st)
                    and any(
                        a.name == st.imported_symbol and (a.asname or a.name) == base
                        for a in n.names
                    )
                    for n in self.w.lens.modules[module.qualname].body
                ),
                "module-import-path",
            )
            self.add(st, "module-alias", alias)
            mod, name = (alias, tail) if tail else alias.rpartition(".")[::2]
        else:
            require(not tail, "module-name")
            mod, name = module.qualname, base
        owner = _one(self.w.keys.get(mod, ()), "module-unknown")
        require(owner.kind is ir.ScopeKind.MODULE, "module-kind")
        tree = self.w.lens.modules[mod]
        stmt = _one(
            (
                n
                for n in tree.body
                if isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and _text(n.targets[0]) == name
                and isinstance(n.value, ast.Dict)
            ),
            "module-assignment",
        )
        op = self.w.single(owner, name)
        require(
            isinstance(op, ir.IRAllocObj) and _span(op) == _span(stmt.value),
            "module-alloc",
        )
        self.index.module_uses(mod, name, stmt.targets[0])
        dummy = Frame(owner, tree, None, {}, frozenset(), {})
        keys = self.literal_map(dummy, stmt.value, op)
        self.add(op, "published-map", name)
        self.gaps.update(("import-completed", "mapping-preserved"))
        self.kinds.add("module")
        return keys

    def field(self, f, key):
        obj, label = key.split(".")
        require(
            f.cls
            and obj == family._first(f.unit)
            and not self.w.binding.get((f.unit.scope_id, obj)),
            "field-owner",
        )
        seq = self.index.chain.local_order(f.cls)
        require(all(label not in self.w.index.writes.get(c, ()) for c in seq), "descriptor")
        init = self.index.chain.member(f.cls, "__init__")
        require(
            init and init.scope is not f.unit and init.binding == "method",
            "initializer",
        )
        variadic_use._body(self.w, init)
        self.index.field_writers(f, init, seq, label)
        start = self.start(init.scope, f.cls)
        owner = family._first(start.unit)
        require(owner and not self.w.binding.get((start.unit.scope_id, owner)), "init-owner")
        self.gaps.update(("constructor-entry", "field-preserved"))
        self.kinds.add("field")
        return self.trace(start, owner + "." + label, None)

    def constrain_receiver(self, root, cls, conflict):
        # Roots records the signed copy and capture chain, starting at
        # the operand. Every alias on this path denotes one receiver.
        for place in root.uses:
            _, scope, raw = place
            require(place == var(scope, raw), "receiver-slot")
            require(self.receivers.setdefault(place, cls) == cls, conflict)
            key = scope, raw
            require(self.constraints.get(key, 7) & 6, "contradictory-test")
            self.nonnull.add(key)

    def receiver(self, f, req, c, *, helper=False):
        _expr, load, root, site, pool = req
        require(c in pool and (not site or c == f.cls), "owner-choice")
        if root.kind == "formal":
            require(root.label not in f.defaults, "default-receiver")
        if root.direct:
            require(root.direct in self.index.chain.local_order(c), "receiver-direct")
        self.constrain_receiver(root, c, "receiver-conflict")
        if load.stmt_id in self.index.allocated:
            cls, assign, origin, store, member = self.index.allocated[load.stmt_id]
            require(c == cls, "field-type")
            self.verify_call(f, assign.value, origin)
            self.stats["helper_binds"] += 1
            require(
                bind(member, origin, None, arguments(origin), bound=True) is not None,
                "receiver-init-arity",
            )
            self.add(origin, "receiver-construction", member.scope.qualname)
            self.add(store, "receiver-write", cls)
            self.gaps.add("normal-construction")
        for operation, sid, label in root.steps:
            self.add(self.w.layout[sid][1], operation, label)
        if root.kind in ("formal", "first"):
            self.add(self.w.layout[root.origin][1], "formal-receiver", root.label + " " + c)
        self.add(load, "helper-receiver" if helper else "checked-receiver", c)

    def provider(self, f, expr, op, current):
        marker = ("provider", op.stmt_id)
        require(marker not in self.active and len(self.active) < 8, "provider-cycle")
        self.active.add(marker)
        try:
            return self.provider_result(f, expr, op, current)
        finally:
            self.active.remove(marker)

    def provider_result(self, f, expr, op, current):
        require(isinstance(expr.func, ast.Attribute), "external-helper")
        proxy = expr.func.value
        if (
            isinstance(proxy, ast.Call)
            and isinstance(proxy.func, ast.Name)
            and proxy.func.id == "super"
        ):
            return self.parent_provider(f, expr, op, current, proxy)
        req = self.index._need(f.unit, op)
        options = []
        for c in req[-1]:
            if req[3] and c != f.cls:
                continue
            try:
                method = _direct_member(self.index, f.unit, op, req, c)
            except Refused:
                continue
            if method.scope is f.unit:
                continue
            info = self.w.lens.defs[method.scope.qualname].node
            if (
                not info.body
                or not isinstance(info.body[-1], ast.Return)
                or info.body[-1].value is None
            ):
                continue
            options.append((c, method))
        # Prefer a provider with its implementation in the same module.
        # Ranking cannot bypass the class, signature or live-slot checks.
        options.sort(
            key=lambda pair: (
                self.w.classes[pair[0]].module_qualname != pair[1].scope.module_qualname
            )
        )
        c, method = self.pick(("provider", op.stmt_id), options)
        self.receiver(f, req, c, helper=True)
        return self.returned(f, expr, op, current, c, method)

    def parent_provider(self, f, expr, op, current, proxy):
        host = family._host(self.w, f.unit)
        require(host and f.cls and not proxy.args and not proxy.keywords, "parent-site")
        site = family._site(self.w, f.unit, op, host)
        require(site and site.pivot == site.owner, "parent-dispatch")
        load = self.w.single(f.unit, op.func_var)
        source = self.w.single(f.unit, load.base_var)
        self.verify_call(f, proxy, source)
        require(
            precedes(f.unit, source, load)
            and precedes(f.unit, load, op)
            and "super" not in f.unit.free_vars,
            "parent-order",
        )
        module = _one(self.w.keys[f.unit.module_qualname], "module")
        require(
            "super" not in module.local_vars
            and not any(
                isinstance(s, ir.IRImportStmt) and s.imported_symbol == "*" for s in module.stmts
            ),
            "parent-shadow",
        )
        seq = self.index.chain.order(f.cls)
        require(seq and all(c in self.w.classes for c in seq), "parent-mro")
        member = family._method(self.index.chain, site, f.cls)
        require(
            member and member.binding == "method" and variadic_use._valid(self.w, member.scope),
            "parent-origin",
        )
        variadic_use._body(self.w, member)
        self.add(source, "parent-proxy", f.cls)
        self.add(load, "parent-method", member.scope.qualname)
        self.kinds.add("parent")
        return self.returned(f, expr, op, current, f.cls, member, after=site.pivot)

    def returned(self, f, expr, op, current, c, method, after=None):
        pos = tuple(v for v, _ in op.pos_args)
        kws = []
        for item, (k, raw) in zip(expr.keywords, op.kw_args, strict=True):
            if k is None:
                keys = self.value(f, item.value, raw, op, current)
                kws.extend((name, "keyword") for name in sorted(keys))
            else:
                kws.append((k, raw))
        require(len(kws) == len({k for k, v in kws}), "duplicate-provider")
        self.add(op, "provider-call", method.scope.qualname)
        child = self.start(method.scope, c, args=(pos, tuple(kws)), call=op, after=after)
        require(
            len([x for x in ast.walk(child.fn) if isinstance(x, ast.Return)]) == 1
            and isinstance(child.fn.body[-1], ast.Return)
            and child.fn.body[-1].value is not None,
            "return-count",
        )
        ret = child.fn.body[-1]
        end = self.at(child, ret, ir.IRReturnStmt)
        require(end.value_var, "no-return")
        for stmt in child.fn.body[:-1]:
            require(
                not any(
                    isinstance(n, (ast.Raise, ast.Yield, ast.YieldFrom)) for n in ast.walk(stmt)
                ),
                "provider-exit",
            )
        if _text(ret.value) is None:
            self.reachable(child, ret.value)
        keys = self.value(child, ret.value, end.value_var, end)
        self.add(end, "map-return", method.scope.qualname)
        self.gaps.add("normal-return")
        self.kinds.add("provider")
        return keys

    def supplier_operand(self, outer, st, raw, expected):
        uses = arguments(st)
        args = (*uses[0], *(v for k, v in uses[1]))
        ordinal = _one((i for i, v in enumerate(args) if v == raw), "shared-operand")
        root = self.roots.inspect(outer.unit, raw, st)
        if not root:
            # Reuse the signed loop proof only when an actual earlier read
            # of this component occurs in the same loop as this call.
            reads = [
                read
                for read in outer.unit.stmts
                if isinstance(read, ir.IRLoadAttr)
                and read.base_var == raw
                and read.stmt_id not in outer.unit.compiler_only_dispatch_ids
                and precedes(outer.unit, read, st)
            ]
            require(reads, "supplier-root")
            load = reads[-1]
            root = unpack_call._loop(self.roots, outer.unit, load)
            require(
                any(
                    isinstance(n, ast.For)
                    and _span(n.target) == _span(self.w.layout[root.steps[1][1]][1])
                    and any(
                        _span(x)[:2] <= _span(st)[:2] and _span(st)[2:] <= _span(x)[2:]
                        for x in n.body
                    )
                    for n in ast.walk(outer.fn)
                ),
                "supplier-loop",
            )
        if root.kind == "formal":
            require(root.label not in outer.defaults, "default-operand")
        if root.direct:
            require(
                root.direct == expected or (root.kind == "first" and expected == outer.cls),
                "supplier-disjoint",
            )
        self.constrain_receiver(root, expected, "supplier-conflict")
        for operation, sid, label in root.steps:
            self.add(self.w.layout[sid][1], operation, label)
        self.add(st, "supplier-operand", f"{ordinal} {expected}")

    def supplied(self, u, cls, key, terminal, expected):
        options = self.index.incoming(u, cls, key)
        caller, st, req, receiver, raw, assigned, plan = self.pick(
            ("incoming", u.scope_id, key), options
        )
        self.kinds.add("supplied")
        outer = self.start(caller, receiver if req[3] else self.index.home(caller))
        self.receiver(outer, req, receiver, helper=True)
        self.verify_call(outer, req[0], st)
        if terminal.kind == "formal":
            operand = _one((r for r, p in plan if p == terminal.label), "missing-receiver")
            require(operand != raw, "supplier-is-map")
            self.supplier_operand(outer, st, operand, expected)
        if _text(assigned) is None:
            self.reachable(outer, req[0])
        keys = self.value(outer, assigned, raw, st)
        self.add(st, "supplier-call", u.qualname)
        self.gaps.add("supplier-entry")
        application = self.start(u, cls, args=arguments(st), call=st, inbound={key: keys})
        self.add(_decl(self.w.units[u.parent_scope_id], u), "supplied-formal", key)
        return application

    def build(self, u, st, req, c):
        expr, _load, root, site, _pool = req
        cls = c if site else self.index.home(u)
        require(len(expr.keywords) == len(st.kw_args), "keyword-arity")
        packs = [
            (kw.value, raw)
            for kw, (k, raw) in zip(expr.keywords, st.kw_args, strict=True)
            if k is None
        ]
        require(len(packs) == 1 and not any(b for _, b in st.pos_args), "mapping")
        ((node, raw),) = packs
        if (
            isinstance(node, ast.Name)
            and node.id in _params(u)
            and not self.w.binding.get((u.scope_id, node.id))
        ):
            f = self.supplied(u, cls, node.id, root, c)
        else:
            f = self.start(u, cls)
        self.receiver(f, req, c)
        self.verify_call(f, expr, st)
        if _text(node) is None:
            self.reachable(f, expr)
        keys = self.value(f, node, raw, st)
        require(self.kinds and self.kinds != {"variadic"}, "ordinary-forward")
        require(len(keys) <= 32, "final-width")
        return Packet((0,), tuple(sorted(keys)), tuple(self.steps), "+".join(sorted(self.kinds)))


class Scanner(unpack_call.Scanner):
    """Reuse the native receiver proof, limiting source exploration per site."""

    def __init__(self, w):
        super().__init__(w)
        self.parents_by_id = {}
        self.ops = {}
        self.calls = defaultdict(list)
        self.supply = {}
        self.abstract = {}
        self.allocated = {}
        self.published = set()
        self.refusals = defaultdict(set)
        for u, st in w.layout.values():
            if not isinstance(st, ir.IRCallStmt) or st.stmt_id in u.compiler_only_dispatch_ids:
                continue
            if arguments(st) is None:
                continue
            load = w.single(u, st.func_var)
            if isinstance(load, ir.IRLoadAttr):
                self.calls[load.attr_name].append((u, st))

    def module_uses(self, mod, name, target):
        if (mod, name) in self.published:
            return
        references = {mod: {name: False}}
        for other, imports in self.w.lens.imports.items():
            for raw, alias in imports.items():
                if alias in (mod, mod + "." + name):
                    references.setdefault(other, {})[raw] = alias == mod
        require(len(references) <= 64, "module-width")
        for other, names in references.items():
            tree = self.w.lens.modules[other]
            parents = {x: n for n in ast.walk(tree) for x in ast.iter_child_nodes(n)}
            for n, p in parents.items():
                if isinstance(n, ast.ImportFrom):
                    require(all(a.name != "*" for a in n.names), "module-star")
                if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    require(n.name not in names, "module-redefinition")
                if not isinstance(n, ast.Name) or n.id not in names or n is target:
                    continue
                require(isinstance(n.ctx, ast.Load), "module-write")
                if names[n.id]:
                    require(
                        isinstance(p, ast.Attribute) and p.value is n,
                        "module-alias-escape",
                    )
                    if p.attr != name:
                        continue
                    n, p = p, parents.get(p)
                    require(isinstance(n.ctx, ast.Load), "module-attribute-write")
                require(isinstance(p, ast.keyword) and p.arg is None, "published-escape")
        self.published.add((mod, name))

    def field_writers(self, f, init, seq, label):
        # Do not lean on a preservation hypothesis to excuse an explicit
        # competing write in another method of the selected class.
        own = self.w.lens.defs[init.scope.qualname].node
        for cls in seq:
            for method in self.w.lens.classes[cls].body:
                if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) or method in (
                    f.fn,
                    own,
                ):
                    continue
                pos = (*method.args.posonlyargs, *method.args.args)
                if not pos:
                    continue
                key = pos[0].arg + "." + label
                for n in ast.walk(method):
                    if isinstance(n, (ast.Attribute, ast.Subscript)) and isinstance(
                        n.ctx, (ast.Store, ast.Del)
                    ):
                        require(
                            _text(n) != key and _text(n.value) != key,
                            "other-field-write",
                        )
                    if isinstance(n, ast.Call):
                        if isinstance(n.func, ast.Attribute) and _text(n.func.value) == key:
                            require(
                                n.func.attr in ("get", "items", "keys", "values", "copy"),
                                "other-field-edit",
                            )
                        if (
                            isinstance(n.func, ast.Name)
                            and n.func.id in ("setattr", "delattr")
                            and len(n.args) >= 2
                            and _text(n.args[0]) == pos[0].arg
                        ):
                            require(
                                isinstance(n.args[1], ast.Constant) and n.args[1].value != label,
                                "other-field-setattr",
                            )

    def constructed_field(self, u, root, load):
        if root.kind != "field":
            return
        host, read = self.w.layout[root.origin]
        if host is not u or read.base_var != family._first(u):
            return
        fn = self.roots.bodies.get(u)
        key = read.base_var + "." + read.attr_name
        writes = [
            n
            for n in ast.walk(fn)
            if _text(n) == key
            and isinstance(n.ctx, (ast.Store, ast.Del))
            and _span(n)[:2] < _span(read)[:2]
        ]
        if not writes:
            return
        target = _one(writes, "field-writes")
        node = self.parents(u, fn)[target]
        require(
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and node in fn.body
            and isinstance(node.value, ast.Call),
            "field-source",
        )
        expr = node.value
        ctor = self.chain.expanded(u.module_qualname, expr.func)
        label = _text(expr.func)
        if isinstance(expr.func, ast.Name):
            require(expr.func.id not in u.local_vars | u.free_vars, "shadowed-constructor")
        elif isinstance(expr.func, ast.Attribute) and label == read.base_var + "." + expr.func.attr:
            owner = self.home(u)
            require(owner, "host-class")
            ctor = owner + "." + expr.func.attr
        require(
            ctor in self.w.classes and not self.is_abstract(ctor),
            "unsupported-field-class",
        )
        require(
            all(
                x in self.w.classes and "__new__" not in self.w.index.writes.get(x, ())
                for x in self.chain.order(ctor)
            ),
            "opaque-field-class",
        )
        init = self.chain.member(ctor, "__init__")
        require(init and init.binding == "method", "implicit-constructor")
        variadic_use._body(self.w, init)
        store = _one(
            (
                s
                for s in self.at(u, target)
                if isinstance(s, ir.IRStoreAttr)
                and s.base_var == read.base_var
                and s.attr_name == read.attr_name
            ),
            "field-store",
        )
        origin = _one(
            (
                s
                for s in self.at(u, expr)
                if isinstance(s, ir.IRCallStmt) and s.target == store.value_var
            ),
            "field-call",
        )
        if isinstance(expr.func, ast.Attribute):
            head = self.w.single(u, origin.func_var)
            require(
                isinstance(head, ir.IRLoadAttr)
                and head.attr_name == expr.func.attr
                and _span(head) == _span(expr.func)
                and precedes(u, head, origin)
                and isinstance(expr.func.value, ast.Name)
                and expr.func.value.id == head.base_var,
                "field-call-label",
            )
        else:
            require(
                isinstance(expr.func, ast.Name) and origin.func_var == expr.func.id,
                "field-call-name",
            )
        require(precedes(u, origin, store) and precedes(u, store, read), "field-order")
        self.allocated[load.stmt_id] = (ctor, node, origin, store, init)
        return ctor

    def is_abstract(self, cls):
        if cls not in self.abstract:
            done = set()
            abstract = False
            for parent in self.chain.local_order(cls):
                for member in self.w.lens.classes[parent].body:
                    if (
                        isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and member.name not in done
                    ):
                        done.add(member.name)
                        for dec in member.decorator_list:
                            text = _text(dec)
                            if text and text.split(".")[-1] in (
                                "abstractmethod",
                                "abstractproperty",
                            ):
                                abstract = True
            self.abstract[cls] = abstract
        return self.abstract[cls]

    def _need(self, u, st):
        expr, load, root, site, pool = super()._need(u, st)
        specific = self.constructed_field(u, root, load)
        if specific:
            pool = (specific,)
        choices = set()
        for c in pool:
            if not self.is_abstract(c):
                choices.add(c)
                continue
            if root.direct or site:
                continue
            member = self.chain.member(c, load.attr_name)
            if member and len(self.desc[c]) <= 64:
                children = [
                    x
                    for x in sorted(self.desc[c])
                    if not self.is_abstract(x) and self.chain.member(x, load.attr_name) == member
                ]
                # The call is conditional on one named concrete receiver.
                # Another subclass inheriting the very same signed method
                # cannot invalidate that receiver's independent C3 lookup.
                choices.update(children)
        require(0 < len(choices) <= 64, "abstract-receiver")
        return expr, load, root, site, sorted(choices)

    def home(self, u):
        parent = self.w.units.get(u.parent_scope_id)
        return parent.qualname if parent and parent.kind is ir.ScopeKind.CLASS else None

    def parents(self, u, fn):
        if u.scope_id not in self.parents_by_id:
            self.parents_by_id[u.scope_id] = {
                x: n for n in ast.walk(fn) for x in ast.iter_child_nodes(n)
            }
        return self.parents_by_id[u.scope_id]

    def at(self, u, n):
        if u.scope_id not in self.ops:
            rows = defaultdict(list)
            for st in u.stmts:
                if st.stmt_id not in u.compiler_only_dispatch_ids:
                    rows[_span(st)].append(st)
            self.ops[u.scope_id] = rows
        return self.ops[u.scope_id].get(_span(n), ())

    def incoming(self, u, cls, key):
        require(cls, "supplier-function")
        cache = (u.scope_id, cls, key)
        if cache in self.supply:
            return self.supply[cache]
        out = []
        label = u.qualname.rpartition(".")[2]
        pool = self.calls.get(label, ())
        require(len(pool) <= 96, "supplier-width")
        for caller, op in pool:
            if caller is u:
                continue
            self.stats["caller_candidates"] += 1
            try:
                req = self._need(caller, op)
                if cls not in req[-1]:
                    continue
                target = _direct_member(self, caller, op, req, cls)
                if target.scope is not u:
                    continue
                self.stats["caller_bindings"] += 1
                plan = bind(target, op, None, arguments(op), bound=_bound(target))
                require(plan, "supplier-arity")
                raw = _one((v for v, p in plan[1] if p == key), "missing-operand")
                expr = req[0]
                nodes = [n for n, (r, star) in zip(expr.args, op.pos_args, strict=True) if r == raw]
                nodes.extend(
                    n.value for n, (k, r) in zip(expr.keywords, op.kw_args, strict=True) if r == raw
                )
                out.append((caller, op, req, cls, raw, _one(nodes, "supplier-alias"), plan[1]))
            except Refused:
                continue
        self.supply[cache] = out
        return out

    def _trial(self, u, st, req, c):
        m = _direct_member(self, u, st, req, c)
        # Already supported unmodified packets belong to the original rule.
        try:
            unpack_keywords.keywords(self.roots, u, st, req[0], self.stats)
        except Refused:
            pass
        else:
            raise Refused("prior-rule")
        choices = [{}]
        attempts = 0
        while choices and attempts < 24:
            options = choices.pop()
            flow = Flow(self, options)
            attempts += 1
            self.stats["shape_trials"] += 1
            try:
                packet = flow.build(u, st, req, c)
                shape = unpack_call._target(st, m, packet, self.stats)
            except _Fork as e:
                key, n = e.args
                choices.extend({**options, key: i} for i in reversed(range(n)))
                continue
            except Refused as e:
                self.stats["failed_" + str(e)] += 1
                self.refusals[st.stmt_id].add(str(e))
                continue
            target = m.scope.qualname
            trail = (
                *packet.steps,
                Step("argument-shape", st.stmt_id, shape),
                Step("bind", st.stmt_id, target),
            )
            row = Candidate(
                u.qualname,
                target,
                _span(st),
                st.stmt_id,
                "keywordflow." + packet.mode + "." + req[2].kind,
                "structural",
                trail,
                tuple(sorted(flow.gaps)),
            )
            require(not reason(self.w, row) and signed_target(row), "structural")
            return row
        if choices:
            self.stats["path_limit"] += 1
        raise Refused("no-path")

    def scan(self, focus=None):
        output = []
        for u, st in self.w.layout.values():
            if not isinstance(st, ir.IRCallStmt) or (focus is not None and st.stmt_id not in focus):
                continue
            if (
                st.stmt_id in u.compiler_only_dispatch_ids
                or not any(k is None for k, _ in st.kw_args)
                or any(b for _, b in st.pos_args)
            ):
                continue
            self.stats["considered"] += 1
            try:
                req = self._need(u, st)
            except Refused as e:
                self.stats["skip_" + str(e)] += 1
                continue
            self.stats["receiver_sites"] += 1
            for c in req[-1]:
                self.stats["class_checks"] += 1
                try:
                    output.append(self._trial(u, st, req, c))
                except Refused as e:
                    self.stats["refused_" + str(e)] += 1
        self.stats["rows"] += len(output)
        self.stats["native_binds"] = sum(
            self.stats[k] for k in ("entry_binds", "exit_binds", "helper_binds", "caller_bindings")
        )
        return output


def guard(engine, row):
    """Only call on a path rederived by Scanner on this publication."""
    w, ev = engine.world, engine.ev
    require(not reason(w, row) and signed_target(row), "not-current")
    unit, call = w.layout[row.statement]
    require(
        call.stmt_id not in ev.closed and var(unit.scope_id, call.func_var) not in ev.known,
        "closed",
    )
    unpack_call.guard(engine, row)
    _Guard(w, ev).check(row)


class _Guard:
    def __init__(self, world, ev):
        self.w, self.ev = world, ev

    def receiver(self, place, cls):
        from pythonstan.tcb_core.gates.indirection_v31.protocol_release import _classes

        w, ev = self.w, self.ev
        require(place not in ev.blocked, "receiver-blocked")
        known = _classes(w, place)
        if known is None and place in ev.known:
            known = {c for _, _, c, _ in ev.anchors.get(place, ())}
        require(known is None or cls in known, "receiver-disjoint")

    def mapping(self, place):
        from pythonstan.tcb_core.gates.indirection_v31.protocol_release import _classes

        w, ev = self.w, self.ev
        require(place not in ev.blocked, "map-blocked")
        known = _classes(w, place)
        require(known is None or "builtins.dict" in known, "map-disjoint")
        require(place not in ev.known or known is not None, "map-closed")

    def invocation(self, u, op, target):
        ev = self.ev
        known = var(u.scope_id, op.func_var)
        require(known not in ev.blocked, "callee-blocked")
        if op.stmt_id in ev.closed or known in ev.known:
            require(
                {t for s, t in ev.exact if s == op.stmt_id} == {target},
                "supplier-closed",
            )
        for raw, _ in op.pos_args:
            require(var(u.scope_id, raw) not in ev.blocked, "input-blocked")
        for k, raw in op.kw_args:
            place = var(u.scope_id, raw)
            require(place not in ev.blocked, "input-blocked")
            if k is None:
                self.mapping(place)

    def check(self, row):
        for action, sid, symbol in row.path:
            u, op = self.w.layout[sid]
            require(u.module_qualname not in self.ev.polluted, "pollution")
            self.operand(action, symbol, u, op)
            self.packet(action, symbol, u, op)

    def receiver_chain(self, u, raw, cls):
        from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies

        for _ in range(7):
            self.receiver(var(u.scope_id, raw), cls)
            prior = self.w.single(u, raw)
            if isinstance(prior, ir.IRCopyVar):
                raw = prior.source
            elif prior is None and raw in u.free_vars:
                parent = Bodies(self.w, None, family._public).source_owner(u, raw)
                require(parent is not None and parent is not u, "receiver-owner")
                u = parent
            else:
                return
        raise Refused("receiver-depth")

    def operand(self, action, symbol, u, op):
        if action in ("checked-receiver", "helper-receiver"):
            self.receiver_chain(u, op.base_var, symbol)
        elif action == "formal-receiver":
            raw, cls = symbol.split(" ", 1)
            self.receiver(var(op.child_scope_id, raw), cls)
        elif action == "parent-proxy":
            self.receiver(var(u.scope_id, family._first(u)), symbol)
            self.invocation(u, op, "builtins.super")
        elif action == "supplier-operand":
            ordinal, cls = symbol.split(" ", 1)
            args, kwargs = arguments(op)
            self.receiver_chain(u, (*args, *(v for k, v in kwargs))[int(ordinal)], cls)
        elif action in (
            "supplier-call",
            "provider-call",
            "bind",
            "receiver-construction",
        ):
            self.invocation(u, op, symbol)
        elif action == "receiver-write":
            self.receiver(var(u.scope_id, op.value_var), symbol)

    def packet(self, action, symbol, u, op):
        w, ev = self.w, self.ev
        if action in ("new-kwargs", "supplied-formal"):
            self.mapping(var(op.child_scope_id, symbol))
        elif action == "module-alias":
            alias = var(u.scope_id, op.target_var)
            require(alias not in ev.blocked and alias not in ev.known, "import-slot")
        elif action in (
            "dict-read",
            "packet-write",
            "map-return",
            "dict-build",
            "dict-literal",
        ):
            raw = getattr(op, "target", None) or getattr(op, "value_var", None)
            require(raw, "packet")
            self.mapping(var(u.scope_id, raw))
            if action == "map-return":
                require(("r", u.scope_id, "") not in ev.blocked, "return-blocked")
            if action == "dict-build":
                self.invocation(u, op, "builtins.dict")
        elif action == "set-key":
            self.mapping(var(u.scope_id, op.base_var))
        elif action == "dict-operator":
            place = var(u.scope_id, op.source)
            require(place not in ev.blocked and place not in ev.known, "dict-source")
        elif action in ("dict-update", "dict-copy", "dict-pop", "dict-setdefault"):
            method = w.single(u, op.func_var)
            require(isinstance(method, ir.IRLoadAttr), "dict-method")
            self.invocation(u, op, "builtins.dict." + method.attr_name)
            self.mapping(var(u.scope_id, method.base_var))
