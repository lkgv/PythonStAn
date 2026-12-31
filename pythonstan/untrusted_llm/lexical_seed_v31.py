"""Optional spare-capacity proposals for direct calls on the first parameter.

A lexical owner is a heuristic. Each proposed symbol goes through the usual
shape check and native method admission. This layer cannot supply a receiver
or authorize a new open port, a closed target or an exact value.
"""
from __future__ import annotations

import ast

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.native_links_v31 import full_span
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection


def _direct(call, reserved):
    host, fn = call.host, call.host.node
    if not host.owner or fn.decorator_list or not isinstance(call.node.func, ast.Attribute):
        return False
    pos = (*fn.args.posonlyargs, *fn.args.args)
    recv = call.node.func.value
    return (bool(pos) and isinstance(recv, ast.Name) and recv.id == pos[0].arg
            and full_span(host.name, call.node) not in reserved)


def _writes(fn):
    """Include bindings with string names, such as handlers and pattern captures."""
    names = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            names.add(node.id)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".")[0])
        elif isinstance(node, ast.MatchMapping):
            names.add(node.rest)
        elif node is not fn and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                                  ast.ClassDef, ast.ExceptHandler,
                                                  ast.MatchAs, ast.MatchStar)):
            names.add(node.name)
    return names


def offers(lens, reserved):
    assigned = {}
    for call in sorted(lens.calls.values(), key=lambda c: c.site):
        if not _direct(call, reserved):
            continue
        host = call.host
        if host.name not in assigned:
            assigned[host.name] = _writes(host.node)
        if call.node.func.value.id in assigned[host.name]:
            continue
        target = host.owner + "." + call.requested
        if {target, host.owner, host.name} & lens.ambiguous:
            continue
        method = lens.defs.get(target)
        if method is not None and method.owner == host.owner and not method.node.decorator_list:
            yield Selection(call, (target,), reason="lexical")


class LexicalTail:
    """Keep all previously reserved expressions, including every active abstention."""

    def __init__(self, original: PlannedSeed, lens: Lens):
        self.original = original
        self.extra = PlannedSeed(lens, offers(lens, original.plan), limit=original.limit,
                                 fallback=False, skip_unbound=True)
        self.extra.plan = {
            span: group for span, group in self.extra.plan.items()
            if len(group) == 1 and group[0][1]
        }
        self.received, self.decisions = [], []
        self.stats = original.stats
        self.rejections = original.rejections

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        items = tuple(ports)
        primary = self.original.propose_verified_seeds(items, symbols, intern, norm)
        self.received = list(self.original.received)
        self.decisions = list(self.original.decisions)
        count = self.original.limit - len(primary)
        if not self.original.fallback or count <= 0:
            return primary
        # An unexplained overlap on a line with a reviewed expression is unsafe
        # for a second proposal even if another AST column happens to match.
        self.extra.plan = {
            w: g for w, g in self.extra.plan.items()
            if w[:2] not in self.original._blocked_lines and w not in self.original.plan
        }
        occupied = {r.target_slot for r in primary}
        self.extra.limit = count
        rest = tuple(p for p in items if p[0] not in occupied)
        tail = self.extra.propose_verified_seeds(rest, symbols, intern, norm)
        self.decisions.extend((*d[:-1], "lexical") for d in self.extra.decisions)
        self.received.extend(self.extra.received)
        self.stats["lexical eligible"] = len(self.extra.plan)
        self.stats["lexical proposed"] = len(tail)
        return (*primary, *tail)
