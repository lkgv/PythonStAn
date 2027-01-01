"""Finite source-derived receiver menus. Never consult a solver, trace or cached reply.

Group repeated uses only within a single lexical function. A group can have
several plausible receivers. A candidate is a pointer into a declaration,
not a value, a permission to close a branch or evidence of participation.
"""

from __future__ import annotations

import ast
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from hashlib import sha256

from pythonstan.frontend.semantic_index_v31 import Fn, dotted, members, production


def stable(row):
    return sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def pos(n):
    return n.lineno, n.col_offset, n.end_lineno, n.end_col_offset


def end(name):
    return name.rsplit(".", 1)[-1]


def key(text):
    return re.sub(r"[^a-z0-9]", "", end(text).lower())


def identifier(n):
    if isinstance(n, ast.Name):
        return n.id
    if isinstance(n, ast.Attribute):
        left = identifier(n.value)
        return left + "." + n.attr if left else ""
    return ""


def path(n):
    if isinstance(n, ast.Call):
        return identifier(n.func)
    if isinstance(n, ast.Subscript):
        return identifier(n.value)
    return identifier(n)


def getter(f):
    return any(dotted(d).endswith("property") for d in f.decorator_list)


@dataclass(frozen=True, order=True)
class Use:
    position: tuple[int, int, int, int]
    member: str
    mode: str


@dataclass(frozen=True)
class Branch:
    owner: str
    uses: tuple[tuple[Use, str], ...]
    evidence: tuple
    rank: int


def reads(node):
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Load, ast.Store)):
        yield (
            node.value,
            Use(pos(node), node.attr, "read" if isinstance(node.ctx, ast.Load) else "write"),
        )
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, (ast.Load, ast.Store)):
        yield (
            node.value,
            Use(
                pos(node), "__getitem__" if isinstance(node.ctx, ast.Load) else "__setitem__", "sub"
            ),
        )


class Menu:
    def __init__(self, d):
        self.d = d
        self.symbols = defaultdict(set)
        self.known = defaultdict(set)
        self.fields = defaultdict(set)
        self.class_decl = defaultdict(set)
        self.fields_used = defaultdict(set)
        self.proxies = set()
        self.sources = defaultdict(list)
        self.getters = set()
        self.functions = {}
        self.usages = defaultdict(lambda: defaultdict(set))
        for name, node in sorted(d.classes.items()):
            if name in d.ambiguous or not production(d.class_modules[name]):
                continue
            for st in node.body:
                if isinstance(st, Fn):
                    self._fn(name, st)
                elif isinstance(st, ast.Assign):
                    for t in st.targets:
                        if isinstance(t, ast.Name):
                            self._field(name, t.id, st.value)
        for name, f in sorted(d.defs.items()):
            if name in d.ambiguous or f.owner in d.ambiguous or not production(f.module):
                continue
            self.functions[name] = f
            for n in members(f.node):
                self._node(f, n)

    def _fn(self, cls, node):
        self.known[cls].add(node.name)
        if node.name == "__getattr__":
            self.proxies.add(cls)
        if getter(node):
            self.getters.add(cls + "." + node.name)
            self.symbols[node.name, "read"].add((cls, cls + "." + node.name))
        for dec in node.decorator_list:
            if dotted(dec) == node.name + ".setter":
                self.symbols[node.name, "write"].add((cls, cls + "." + node.name))
        if node.name in ("__getitem__", "__setitem__"):
            self.symbols[node.name, "sub"].add((cls, cls + "." + node.name))

    def _field(self, cls, attr, value):
        self.known[cls].add(attr)
        if not isinstance(value, ast.Call):
            return
        module = self.d.class_modules[cls]
        target = self.d.resolve(module, identifier(value.func), self.d.classes)
        if target:
            self.class_decl[cls, attr].add(target)
            for role, special in (("read", "__get__"), ("write", "__set__")):
                member = target + "." + special
                if member in self.d.defs and member not in self.d.ambiguous:
                    self.symbols[attr, role].add((cls, member))

    def _node(self, f, n):
        for recv, use in reads(n):
            token = identifier(recv)
            if not token:
                continue
            if use.mode == "write" and token == "self" and f.owner:
                self.known[f.owner].add(use.member)
            self.usages[f.name][token].add(use)
            if f.owner and token.startswith("self."):
                self.fields_used[f.owner, token].add(use.member)
        if isinstance(n, (ast.Assign, ast.NamedExpr)):
            targets = n.targets if isinstance(n, ast.Assign) else (n.target,)
            for t in targets:
                left = identifier(t)
                if not left:
                    continue
                self.sources[f.name, left].append((pos(n), f.name, n))
                if f.owner and left.startswith("self."):
                    self.sources[f.owner, left].append((pos(n), f.name, n))
                    self.fields[f.owner, left].add(path(n.value))

    def routes(self, host, receiver):
        f = self.functions[host]
        result = set()
        todo = [(host, receiver)]
        seen = set(todo)
        for name, text in todo:
            for scope in (name, self.functions[name].owner):
                if not scope:
                    continue
                for at, origin, node in self.sources.get((scope, text), ()):
                    result.add((origin, at))
                    token = identifier(node.value)
                    if token and len(todo) < 12 and (origin, token) not in seen:
                        seen.add((origin, token))
                        todo.append((origin, token))
            if "." in text:
                prefix = text.rpartition(".")[0]
                if len(todo) < 12 and (name, prefix) not in seen:
                    seen.add((name, prefix))
                    todo.append((name, prefix))
        return sorted(result, key=lambda pair: (pair[0] != f.name, pair))

    def _rank(self, f, token, owner, sites, all_members):
        related = owner == f.owner or bool(f.owner and owner in self.d.ancestry(f.owner))
        same_mod = self.d.class_modules[owner] == f.module
        name = key(owner)
        suffix = key(token)
        word = len(name) >= 3 and suffix == name
        weak = (
            not word
            and min(len(name), len(suffix)) >= 3
            and (suffix.endswith(name) or name.endswith(suffix))
        )
        vocabulary = set(self.known[owner])
        for parent in self.d.ancestry(owner):
            vocabulary.update(self.known.get(parent, ()))
        covered = len({s.member for s, _ in sites})
        overlap = len(vocabulary & all_members)
        repeated = len(self.fields_used.get((f.owner, token), set()) & vocabulary)
        types = self.class_decl.get((f.owner, end(token)), ())
        assign = self.fields.get((f.owner, token), ())
        typed = owner in types or any(key(term) == name for term in assign if term)
        lexical = token in ("self", "cls")
        clues = (
            int(related and lexical),
            int(typed),
            int(word),
            int(weak),
            covered,
            overlap,
            repeated,
            int(same_mod),
        )
        weights = (400, 52, 32, 12, 16, 7, 4, 5)
        return clues, sum(min(a, 6) * b for a, b in zip(clues, weights, strict=True))

    def _options(self, f, token, uses, alternatives):
        by = defaultdict(set)
        for use in sorted(uses):
            for c, target in self.symbols.get((use.member, use.mode), ()):
                if (
                    token in ("self", "cls")
                    and f.owner
                    and c != f.owner
                    and c not in self.d.ancestry(f.owner)
                    and f.owner not in self.d.ancestry(c)
                ):
                    continue
                by[c].add((use, target))
        if not by:
            return by
        # Only offer fallbacks as competing explanations of real getter reads.
        # A fallback cannot target a name already declared by the same hierarchy.
        if alternatives and token not in ("self", "cls"):
            attrs = {u for u in uses if u.mode == "read" and self.symbols.get((u.member, "read"))}
            for c in sorted(self.proxies):
                if c in by:
                    continue
                parents = {c, *self.d.ancestry(c)}
                for use in sorted(attrs):
                    if not any(use.member in self.known.get(owner, ()) for owner in parents):
                        by[c].add((use, c + ".__getattr__"))
        return by

    def menus(self, *, alternatives=False):
        for host in sorted(self.usages):
            f = self.functions[host]
            for token, uses in sorted(self.usages[host].items()):
                by = self._options(f, token, uses, alternatives)
                if not by:
                    continue
                branches = []
                for c, choices in sorted(by.items()):
                    clues, rank = self._rank(f, token, c, choices, {s.member for s in uses})
                    if all(q.endswith(".__getattr__") for _, q in choices):
                        rank -= 36
                    branches.append(Branch(c, tuple(sorted(choices)), clues, rank))
                ordered = sorted(branches, key=lambda b: (-b.rank, stable([host, token, b.owner])))
                if alternatives:
                    # Reserve room for the first two fallbacks and six normal owners.
                    direct = [
                        b for b in ordered if not all(t.endswith(".__getattr__") for _, t in b.uses)
                    ]
                    fallback = [
                        b for b in ordered if all(t.endswith(".__getattr__") for _, t in b.uses)
                    ]
                    ordered = sorted(
                        direct[:6] + fallback[:2],
                        key=lambda b: (-b.rank, stable([host, token, b.owner])),
                    )
                identifier_ = stable([self.d.digest, host, token])[:36]
                routes = self.routes(host, token)
                yield dict(
                    group=identifier_,
                    host=host,
                    token=token,
                    size=len(ordered),
                    routes=routes[:24],
                    choices=[asdict(c) for c in ordered[:12]],
                )
