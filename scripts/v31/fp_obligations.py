"""Static inventory of nonlocal requests. No labels, results, or old refusals are inputs."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import dotted, members
from pythonstan.tcb_core.options import ContractKind as K
from pythonstan.untrusted_llm.fixpoint_prompts import clip, compact, digest

from scripts.v31.fp_questions import (
    INSTRUCTIONS as INSTRUCTIONS, LIMITS, PANEL_LIMITS, SENTINEL as SENTINEL,
    answer as answer, job as job,
)


@dataclass(frozen=True)
class Task:
    kind: str
    scope: str
    subject: str
    related: tuple[str, ...]
    focus: str
    priority: int = 0

    @property
    def key(self):
        return digest(compact((self.kind, self.scope, self.subject, self.related, self.focus)))[:18]


def first(node):
    args = (*node.args.posonlyargs, *node.args.args)
    return args[0].arg if args else None


def params(node):
    return [a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)]


def test_subjects(x):
    if isinstance(x, ast.Call) and dotted(x.func) in ("isinstance", "issubclass") and x.args:
        return dotted(x.args[0])
    if isinstance(x, ast.Compare) and any(isinstance(o, (ast.Is, ast.IsNot)) for o in x.ops):
        return dotted(x.left)
    return None


def declared_field(fn, n):
    if isinstance(n, ast.Attribute) and dotted(n.value) == first(fn.node):
        return n.attr
    return None


def prefix(key):
    if (
        isinstance(key, ast.BinOp)
        and isinstance(key.op, (ast.Mod, ast.Add))
        and isinstance(key.left, ast.Constant)
        and type(key.left.value) is str
    ):
        return key.left.value.partition("%")[0]
    if isinstance(key, ast.JoinedStr) and key.values and isinstance(key.values[0], ast.Constant):
        return key.values[0].value
    return ""


class ScopeBook:
    def __init__(self, lens):
        self.lens = lens
        self.nodes = {
            q: tuple(members(fn.node)) for q, fn in lens.defs.items() if q not in lens.ambiguous
        }
        self.writers = defaultdict(list)
        self.readers = defaultdict(list)
        self.callers = defaultdict(list)
        self.callees = defaultdict(set)
        for q, nodes in sorted(self.nodes.items()):
            f = lens.defs[q]
            for n in nodes:
                if isinstance(n, ast.Call):
                    self.calls(f, n)
                if f.owner:
                    self.fields(f, n)
        self.shared()

    def calls(self, f, n):
        short = dotted(n.func).split(".")[-1]
        pool = self.lens.by_short.get(short, ())
        require = self.lens.resolve(f.module, dotted(n.func), self.lens.defs)
        if require:
            pool = [require]
        for target in pool:
            if f.name == target:
                continue
            host = self.lens.defs[target]
            if (
                isinstance(n.func, ast.Attribute)
                and dotted(n.func.value) in ("self", "cls")
                and host.owner not in {f.owner, *self.lens.ancestry(f.owner)}
            ):
                continue
            if not self_match(n, host):
                continue
            self.callers[target].append((f.name, n))
            self.callees[f.name].add(target)

    def fields(self, f, n):
        if isinstance(n, ast.Assign):
            for target in n.targets:
                sub = isinstance(target, ast.Subscript)
                field = declared_field(f, target.value if sub else target)
                if field:
                    self.writers[f.owner, field].append(
                        (f.name, sub or isinstance(n.value, ast.Dict), n)
                    )
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr in ("update", "setdefault")
        ):
            field = declared_field(f, n.func.value)
            if field:
                self.writers[f.owner, field].append((f.name, True, n))
        self._reads(f, n)

    def _reads(self, f, n):
        if isinstance(n, ast.Subscript) and isinstance(n.ctx, ast.Load):
            field = declared_field(f, n.value)
            if field:
                self.readers[f.owner, field].append((f.name, True, n))
        if isinstance(n, (ast.Call, ast.Return)):
            v = n.func if isinstance(n, ast.Call) else n.value
            if isinstance(v, ast.Attribute) and isinstance(v.value, ast.Attribute):
                v = v.value
            field = declared_field(f, v)
            if field:
                self.readers[f.owner, field].append((f.name, False, n))

    def shared(self):
        for cls, node in self.lens.classes.items():
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    for t in stmt.targets:
                        if isinstance(t, ast.Name) and isinstance(stmt.value, (ast.Dict, ast.Call)):
                            self.writers[cls, t.id].append(
                                (cls, isinstance(stmt.value, ast.Dict), stmt)
                            )

    def slots(self):
        for (owner, key), writers in self.writers.items():
            for (reader, k), uses in self.readers.items():
                if k != key or (reader != owner and owner not in self.lens.ancestry(reader)):
                    continue
                yield from self._slot_requests(key, writers, uses)

    @staticmethod
    def _is_candidate(node):
        return isinstance(node, ast.Assign) and isinstance(node.value, (ast.Call, ast.Name, ast.IfExp))

    @staticmethod
    def _supports(sites):
        return tuple(dict.fromkeys(w for w, _, _ in sites))

    def _slot_requests(self, key, writers, uses):
        for q, sub, n in uses:
            sites = [w for w in writers if w[0] != q]
            if not sites:
                continue
            ismap = any(d for _, d, _ in sites)
            if sub and not ismap:
                continue
            supports = self._supports(sites)
            if not ismap and not any(self._is_candidate(node) for _, _, node in sites):
                continue
            kind = K.MAP if ismap else K.FIELD
            rank = 10 * int(sub) + 3 * len(supports) + 2 * int(isinstance(n, ast.Return))
            yield Task(kind.value, q, key, supports[:5], clip(ast.unparse(n), 210), rank)

    def named_helpers(self, q, fs):
        relevant = sorted(fs, key=lambda s: (s not in self.callees[q], s))
        usage = sorted({u for u, _ in self.callers[q]})
        return tuple(dict.fromkeys([*relevant[:2], *usage[:2]]))

    def _references(self, q, f, nodes):
        refs = {
            self.lens.resolve(f.module, dotted(n.func), self.lens.classes)
            for n in nodes
            if isinstance(n, ast.Call)
        } - {None}
        if self.callees.get(q):
            for other in self.callees[q]:
                o = self.lens.defs[other]
                refs.update(
                    x
                    for t in self.nodes.get(other, ())
                    if isinstance(t, ast.Call)
                    and (x := self.lens.resolve(o.module, dotted(t.func), self.lens.classes))
                )
        return refs

    def _returned_families(self, q, f, returns):
        direct = {
            self.lens.resolve(f.module, dotted(v.func), self.lens.classes)
            for v in returns
            if isinstance(v, ast.Call)
        } - {None}
        helper = {
            h
            for h in self.callees[q]
            if any(
                isinstance(v, ast.Call)
                and dotted(v.func).split(".")[-1] == self.lens.defs[h].short
                for v in returns
            )
        }
        return direct, helper

    @staticmethod
    def _family_candidate(helper, direct, related, returns, refs):
        if not related or (not helper and not direct and len(refs) < 2):
            return False
        # Skip a local one-constructor wrapper with no other return possibility.
        return bool(helper) or not len(returns) == len(direct) == 1

    def families(self):
        for q, nodes in self.nodes.items():
            f = self.lens.defs[q]
            returns = [n.value for n in nodes if isinstance(n, ast.Return)]
            # A locally constructed literal or primitive is handled by the structural pass.
            if not returns or all(local_shape(expr, nodes) for expr in returns):
                continue
            refs = self._references(q, f, nodes)
            if not refs:
                continue
            if not any(isinstance(v, (ast.Call, ast.IfExp, ast.Name)) for v in returns):
                continue
            direct, helper = self._returned_families(q, f, returns)
            related = self.named_helpers(q, helper)
            if not self._family_candidate(helper, direct, related, returns, refs):
                continue
            rank = 4 * int(bool(direct)) + 3 * int(len(returns) > 1) + min(len(refs), 5)
            yield Task(K.ENVELOPE.value, q, "return", related, compact(sorted(refs)[:12]), rank)

    @staticmethod
    def _returned_names(nodes):
        return {
            n.value.id
            for n in nodes
            if isinstance(n, ast.Return) and isinstance(n.value, ast.Name)
        }

    def normal(self):
        for q, nodes in self.nodes.items():
            if not self.callers[q] or not any(isinstance(n, ast.Raise) for n in nodes):
                continue
            fn = self.lens.defs[q]
            formals = set(params(fn.node))
            returns = self._returned_names(nodes)
            for x in nodes:
                subject = test_subjects(x)
                if not subject or subject not in formals:
                    continue
                if fn.owner and subject == first(fn.node):
                    continue
                uses = self.named_helpers(q, ())
                if not returns:
                    continue
                yield Task(
                    K.NORMAL.value,
                    q,
                    subject,
                    uses,
                    clip(ast.unparse(x), 230),
                    int(subject in returns) * 5 + len(uses),
                )

    def reflective(self):
        for q, nodes in self.nodes.items():
            f = self.lens.defs[q]
            yield from self._reflections(f, q, nodes)

    @staticmethod
    def _getattr_pattern(n, nodes=()):
        if not isinstance(n, ast.Call) or dotted(n.func) != "getattr" or len(n.args) < 2:
            return None
        key = n.args[1]
        if not isinstance(key, ast.Name):
            return prefix(key)
        stores = [item for item in nodes if isinstance(item, ast.Name)
                  and item.id == key.id and isinstance(item.ctx, (ast.Store, ast.Del))]
        if len(stores) != 1:
            return None
        return ScopeBook._written_prefix(n, nodes, stores)

    @staticmethod
    def _written_prefix(n, nodes, stores):
        for item in nodes:
            if not isinstance(item, (ast.Assign, ast.AnnAssign)):
                continue
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            if targets == stores and (item.end_lineno, item.end_col_offset) <= (n.lineno, n.col_offset):
                return prefix(item.value)
        return None

    def _reflections(self, f, q, nodes):
        for n in nodes:
            pattern = self._getattr_pattern(n, nodes)
            if not pattern or not pattern.isidentifier():
                continue
            names = [s for s, fn in self.lens.defs.items() if fn.short.startswith(pattern)]
            others = self.named_helpers(q, names) or tuple(self.lens.by_short[f.short][:2])
            others = tuple(s for s in others if s != q)
            # Static structural family can have no implementation inside the closed snapshot.
            if not others and f.owner:
                others = (f.owner,)
            if not others:
                continue
            yield Task(
                K.PREFIX.value, q, pattern, others, clip(ast.unparse(n), 230), len(names)
            )

    def _fallback_formals(self, fn, nodes):
        flags = [
            x
            for x in fn.node.args.defaults
            if isinstance(x, ast.Constant) and type(x.value) is bool
        ]
        if len(flags) < 2:
            return set()
        formals = set(params(fn.node)) - {first(fn.node)}
        possible = self._returned_names(nodes) & formals
        if not possible or not any(isinstance(n, ast.Tuple) for n in nodes):
            return set()
        return possible

    def _identity_checks(self, caller):
        return [
            n
            for n in self.nodes[caller]
            if isinstance(n, ast.Compare)
            and any(isinstance(o, (ast.Is, ast.IsNot)) for o in n.ops)
        ]

    def sentinel(self):
        for q, nodes in self.nodes.items():
            fn = self.lens.defs[q]
            if not fn.owner:
                continue
            possible = self._fallback_formals(fn, nodes)
            if not possible:
                continue
            seen = set()
            for caller, call in self.callers[q]:
                if caller in seen:
                    continue
                if not any(k.arg in possible for k in call.keywords):
                    continue
                guards = self._identity_checks(caller)
                if not guards:
                    continue
                seen.add(caller)
                yield Task(
                    "sentinel", q, "return", (caller,), clip(ast.unparse(call), 200), len(guards)
                )

    def tasks(self, *, panel=False):
        result = {}
        for t in (
            *self.slots(),
            *self.normal(),
            *self.families(),
            *self.reflective(),
            *self.sentinel(),
        ):
            group = t.scope
            if t.kind in (K.FIELD.value, K.MAP.value):
                group = self.lens.defs[t.scope].owner
            key = t.kind, group, t.subject, t.related if t.kind == "sentinel" else ()
            if key not in result or result[key].priority < t.priority:
                result[key] = t
        cap = PANEL_LIMITS if panel else LIMITS
        limits = {k.value: n for k, n in cap.items()} | {"sentinel": 12}
        count = Counter()
        for t in sorted(result.values(), key=lambda x: (x.kind, -x.priority, x.key)):
            if count[t.kind] < limits[t.kind]:
                count[t.kind] += 1
                yield t


def local_shape(expr, nodes):
    if isinstance(expr, ast.Name):
        stores = [
            n.value
            for n in nodes
            if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == expr.id for t in n.targets)
        ]
        return bool(stores) and all(literal(v) for v in stores)
    return literal(expr)


def literal(expr):
    if isinstance(
        expr,
        (
            ast.Dict,
            ast.List,
            ast.Tuple,
            ast.Constant,
            ast.Set,
            ast.DictComp,
            ast.ListComp,
            ast.SetComp,
        ),
    ):
        return True
    return isinstance(expr, ast.Call) and dotted(expr.func) in (
        "str",
        "int",
        "dict",
        "list",
        "set",
        "tuple",
        "bool",
        "float",
        "bytes",
    )


def self_match(n, host):
    if len(n.args) + len(n.keywords) + (1 if host.owner else 0) > len(params(host.node)) and not (
        host.node.args.vararg or host.node.args.kwarg
    ):
        return False
    return all(k.arg in params(host.node) for k in n.keywords) or host.node.args.kwarg is not None
