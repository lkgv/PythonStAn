"""Bounded source witnesses for positive, input-independent method receivers.

A concrete run witnesses one possible value, never a complete target set. The
interpreter has no data inputs. Only the current parser trees are accessible.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
import sys

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Bound, Class, Function, Instance, MethodCaller, Unknown, require,
)
from pythonstan.tcb_core.gates.finite_ops_v31 import attribute
from pythonstan.tcb_core.gates.invocation_trace_v31 import _Ordinary, _REFUSALS, _guard
from pythonstan.tcb_core.gates.proof_index_v31 import _span


class _NoData:
    def read(self, name):
        raise Unknown("an input would be required")


@dataclass(frozen=True, slots=True)
class Candidate:
    host: str
    span: tuple[int, int, int, int]
    method: Function
    obj: Instance
    mode: str
    handle: Bound | None


def _bound(target, args):
    if isinstance(target, MethodCaller) and not target.args and len(args) == 1:
        return attribute(args[0], target.name), "operator"
    return target, "method"


def _candidate(target, args, node, host):
    bound, mode = _bound(target, args)
    if not isinstance(bound, Bound) or len(bound.prefix) != 1:
        return None
    obj, = bound.prefix
    method = bound.target
    if not isinstance(obj, Instance) or not isinstance(method, Function) or method.mode != "method":
        return None
    if method.name != obj.owner.name + "." + method.syntax.name:
        return None
    return Candidate(host, _span(node), method, obj, mode, bound if mode == "method" else None)


class _Machine(_Ordinary):
    def __init__(self, trees):
        super().__init__(trees, _NoData(), 4096)
        self.objects = {}
        self.observed = defaultdict(set)
        self.candidates = []
        self.nesting = set()

    def expr(self, node, fr):
        result = super().expr(node, fr)
        if isinstance(result, (Instance, Bound)) and isinstance(node, (ast.Call, ast.Subscript, ast.Attribute)):
            self.observed[fr.fn.name, _span(node)].add(result)
        return result

    def dispatch(self, target, args, at):
        if self.position is None or self.position in self.nesting:
            return super().dispatch(target, args, at)
        node, host = self.position
        if not isinstance(node, ast.Call) or at != (host.name, node.lineno):
            return super().dispatch(target, args, at)
        key = self.position
        self.nesting.add(key)
        try:
            result = super().dispatch(target, args, at)
        finally:
            self.nesting.remove(key)
        if isinstance(target, Class) and isinstance(result, Instance) and result.owner is target:
            self.objects[result] = host.name, _span(node)
        if candidate := _candidate(target, args, node, host.name):
            if (at[0], candidate.method.name, at[1]) in self.calls:
                self.candidates.append(candidate)
        return result


def _compiled(ctx):
    trees = ctx.lens.modules
    require(0 < len(trees) <= 24 and set(trees) == set(ctx.module), "compilation coverage")
    require(not ctx.lens.packages and not ctx.residuals, "flat modules")
    require(not set(trees).intersection(sys.stdlib_module_names), "standard module alias")
    for name in trees:
        require(name.isidentifier() and ctx.signed(name) is ctx.module[name], "module identity")
    _guard(trees)
    return trees


def _trace(ctx, entry):
    mod, name = entry.split(".")
    require(mod.isidentifier() and name.isidentifier(), "no-argument function")
    running = _Machine(_compiled(ctx))
    fn = running.load(mod).bindings[name]
    require(isinstance(fn, Function) and fn.name == entry and fn.mode == "direct", "foreign root")
    require(ctx.signed(entry) is not None and not fn.params, "root binding")
    running.transfer(fn, (), None)
    return running


def trace(ctx):
    """Withhold all observations on refusal, partial evaluation or exhaustion."""
    plan = ctx.s._plan
    if not plan.finite_root:
        return None
    try:
        return _trace(ctx, plan.finite_root)
    except _REFUSALS:
        return None
