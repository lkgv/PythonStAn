"""Check a bounded literal path to a module alias call.

This is a sufficient witness for the prefix of a single physical invocation.
All values are reconstructed in a private environment. No project code runs.
Unsupported statements, effects, defaults or missing inputs stop the proof.
Only normal fall-through grants use of the next statement on the path.
"""

from __future__ import annotations

import ast

from pythonstan.tcb_core.gates import demand_sites_v31 as sites
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_protocol_v31 import _pristine


def _key(value):
    require(type(value) in (str, int, bool, bytes, type(None)))
    return value


def _default(node):
    # Mutable defaults can escape across independent invocations.
    require(isinstance(node, ast.Constant))
    return _key(node.value)


class EarlierExit(Refused):
    """This particular invocation cannot reach the proposed expression."""


class LiteralPath:
    """Restrict branch decisions to exact built-in values and private copies."""

    def __init__(self, builtin, limit=384):
        self.builtin = builtin
        self.env = {}
        self.fuel = limit
        self.builtins = set()

    def _tick(self):
        self.fuel -= 1
        require(self.fuel >= 0)

    def value(self, node):
        self._tick()
        if isinstance(node, ast.Name):
            require(node.id in self.env)
            return self.env[node.id]
        if isinstance(node, ast.Constant):
            return _key(node.value)
        if isinstance(node, (ast.List, ast.Tuple)):
            items = [self.value(x) for x in node.elts]
            return tuple(items) if isinstance(node, ast.Tuple) else items
        if isinstance(node, ast.Dict):
            return {
                _key(self.value(k)): self.value(v)
                for k, v in zip(node.keys, node.values, strict=True)
            }
        if isinstance(node, ast.Subscript):
            return self.item(node)
        return self.operation(node)

    def item(self, node):
        base = self.value(node.value)
        key = _key(self.value(node.slice))
        if type(base) is dict:
            require(key in base)
        else:
            require(type(base) in (list, tuple, str, bytes) and type(key) is int)
            require(-len(base) <= key < len(base))
        return base[key]

    def operation(self, node):
        if isinstance(node, ast.IfExp):
            return self.value(node.body if self.value(node.test) else node.orelse)
        if isinstance(node, ast.BoolOp):
            value = self.value(node.values[0])
            for nxt in node.values[1:]:
                if bool(value) == isinstance(node.op, ast.Or):
                    break
                value = self.value(nxt)
            return value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not self.value(node.operand)
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            return self.compare(node)
        if isinstance(node, ast.Call) and not node.keywords:
            return self.call(node)
        raise Refused

    def compare(self, node):
        left, right = self.value(node.left), self.value(node.comparators[0])
        op = node.ops[0]
        if isinstance(op, (ast.Is, ast.IsNot)):
            require(right is None or type(right) is bool)
            return (left is right) == isinstance(op, ast.Is)
        if isinstance(op, (ast.Eq, ast.NotEq)):
            return (_key(left) == _key(right)) == isinstance(op, ast.Eq)
        if isinstance(op, (ast.In, ast.NotIn)):
            if type(right) in (list, tuple):
                for item in right:
                    _key(item)
            else:
                require(type(right) is dict)
            return (_key(left) in right) == isinstance(op, ast.In)
        raise Refused

    def _name(self, node):
        require(isinstance(node, ast.Name) and self.builtin(node.id))
        self.builtins.add(node.id)
        return node.id

    def _instance(self, args):
        require(len(args) == 2)
        value = self.value(args[0])
        target = args[1]
        terms = target.elts if isinstance(target, ast.Tuple) else [target]
        require(len(terms) <= 32)
        names = {self._name(n) for n in terms}
        require(names.issubset({"int", "str", "bool", "bytes", "list", "tuple", "dict"}))
        # Only exact built-in types can occur. bool is a proper subclass of int.
        return type(value).__name__ in names or (type(value) is bool and "int" in names)

    def _builtin_call(self, node):
        name = self._name(node.func)
        if name == "isinstance":
            return self._instance(node.args)
        if name == "dict":
            require(len(node.args) <= 1)
            value = self.value(node.args[0]) if node.args else {}
            require(type(value) is dict)
            return dict(value)
        require(len(node.args) == 1)
        value = self.value(node.args[0])
        if name == "bool":
            return bool(value)
        require(type(value) in (list, tuple, str, bytes, dict))
        if name == "len":
            return len(value)
        require(name in ("list", "tuple") and len(value) <= self.fuel)
        return list(value) if name == "list" else tuple(value)

    def call(self, node):
        if isinstance(node.func, ast.Name):
            return self._builtin_call(node)
        require(isinstance(node.func, ast.Attribute))
        target = self.value(node.func.value)
        if node.func.attr == "copy":
            require(type(target) in (list, dict) and not node.args)
            return target.copy()
        require(type(target) is dict and len(node.args) in (1, 2))
        key = _key(self.value(node.args[0]))
        default = self.value(node.args[1]) if len(node.args) == 2 else None
        if node.func.attr == "get":
            return target.get(key, default)
        require(node.func.attr == "setdefault")
        return target.setdefault(key, default)

    def before(self, suite, terminal):
        """Walk only the selected branch and stop before evaluating the terminal."""
        for stmt in suite:
            self._tick()
            if isinstance(stmt, (ast.Assign, ast.Expr, ast.Return)) and stmt.value is terminal:
                return True
            if isinstance(stmt, ast.Raise) and stmt.exc is terminal:
                require(stmt.cause is None)
                return True
            if isinstance(stmt, ast.If):
                branch = stmt.body if self.value(stmt.test) else stmt.orelse
                if self.before(branch, terminal):
                    return True
            elif isinstance(stmt, ast.For):
                if self.loop(stmt, terminal):
                    return True
            elif isinstance(stmt, ast.Assign):
                require(len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name))
                self.env[stmt.targets[0].id] = self.value(stmt.value)
            elif isinstance(stmt, ast.Expr):
                self.value(stmt.value)
            elif isinstance(stmt, (ast.Raise, ast.Return)):
                raise EarlierExit
            elif not isinstance(stmt, ast.Pass):
                raise Refused
        return False

    def loop(self, node, terminal):
        require(isinstance(node.target, ast.Name) and not node.orelse)
        items = self.value(node.iter)
        require(type(items) in (tuple, list) and len(items) <= self.fuel)
        for value in items:
            self._tick()
            self.env[node.target.id] = value
            if self.before(node.body, terminal):
                return True
        return False

    def actuals(self, expr):
        require(not any(isinstance(v, ast.Starred) for v in expr.args))
        args = [self.value(arg) for arg in expr.args]
        named = {}
        for kw in expr.keywords:
            require(kw.arg and kw.arg not in named)
            named[kw.arg] = self.value(kw.value)
        return args, named

    def enter(self, formals, actuals):
        # CallBindProcessor independently validates the actual invocation.
        # Never substitute an abstract receiver as a literal or branch operand.
        params = list(formals.posonlyargs) + list(formals.args)
        require(params)
        receiver = params[0].arg
        supplied, keywords = actuals
        names = [p.arg for p in params[1:]]
        require(receiver not in keywords)
        require(all(p.arg not in keywords for p in formals.posonlyargs))
        bound = dict(zip(names, supplied, strict=False))
        if formals.vararg:
            bound[formals.vararg.arg] = tuple(supplied[len(names) :])
        else:
            require(len(supplied) <= len(names))
        optional = dict(
            zip((p.arg for p in reversed(params)), reversed(formals.defaults), strict=False)
        )
        optional.update(
            (p.arg, d)
            for p, d in zip(formals.kwonlyargs, formals.kw_defaults, strict=True)
            if d is not None
        )
        for name in [*names, *(p.arg for p in formals.kwonlyargs)]:
            if name in bound:
                require(name not in keywords)
            elif name in keywords:
                bound[name] = keywords.pop(name)
            else:
                require(name in optional)
                bound[name] = _default(optional[name])
        if formals.kwarg:
            bound[formals.kwarg.arg] = keywords
        else:
            require(not keywords)
        self.env = bound


def _fresh_builtin(ctx, world, owner, name):
    module = ctx.module[owner.module_qualname]
    return (
        _pristine(world, owner, name)
        and name not in module.local_vars
        and not ctx.writers.get((module.scope_id, name))
        and "__builtins__" not in module.local_vars
        and not {name, "__builtins__", None, "*"}.intersection(ctx.s._attribute_writes)
    )


def _entered(ctx, world, path, host):
    """Prove literal guards and arguments along the same chain as the receiver."""
    source = path[0].source
    state = LiteralPath(lambda name, scope=source: _fresh_builtin(ctx, world, scope, name))
    for link in path:
        require(source is link.source)
        require(state.before(sites.function(ctx, source).body, link.syntax))
        actuals = state.actuals(link.syntax)
        source = link.host
        state.enter(sites.function(ctx, source).args, actuals)
        state.builtin = lambda name, scope=source: _fresh_builtin(ctx, world, scope, name)
    require(source is host)
    return state


def _arrive(state, body, calls):
    require(len(calls) == 1 and state.before(body.body, calls[0]))
    state.actuals(calls[0])


def check_raise(ctx, world, path, host, terminal):
    """A driver has concrete inputs. Recheck the actual branch including every earlier exit."""
    state = _entered(ctx, world, path, host)
    body = sites.function(ctx, host)
    calls = [
        node.exc
        for node in ast.walk(body)
        if isinstance(node, ast.Raise)
        and isinstance(node.exc, ast.Call)
        and _span(node.exc) == _span(terminal)
    ]
    _arrive(state, body, calls)
    return frozenset(state.builtins)


def check(ctx, world, path, host, terminal):
    """Require ordinary fall-through and evaluable inputs to a bound method."""
    state = _entered(ctx, world, path, host)
    body = sites.function(ctx, host)
    calls = [
        stmt.value
        for stmt in body.body
        if isinstance(stmt, (ast.Return, ast.Assign, ast.Expr))
        and isinstance(stmt.value, ast.Call)
        and _span(stmt.value) == _span(terminal)
    ]
    _arrive(state, body, calls)
    return frozenset(state.builtins)
