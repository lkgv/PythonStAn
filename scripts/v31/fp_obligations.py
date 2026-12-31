"""Static inventory of nonlocal requests. No labels, results, or old refusals are inputs."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import dotted, members
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery
from pythonstan.untrusted_llm.fixpoint_prompts import body, clip, compact, decode, digest, take

INSTRUCTIONS = {
    K.MAP: (
        "Which finite set of literal string keys is established across these different"
        " methods? Return complete keys up to 16. If key space is external but the "
        "values are bounded by project classes, give that complete class set instead."
    ),
    K.FIELD: (
        "Which concrete project classes can this object field hold across the writes "
        "and the read? Give the complete set of qualified project classes."
    ),
    K.PREFIX: (
        "Which qualified repository method declarations can be reached by this "
        "reflective dispatch? Cover the requested prefix under the actual receiver and"
        " inherited alternatives. Include only reachable implementations."
    ),
    K.NORMAL: (
        "Which single project class contains the returned argument on normal return? "
        "For a guard against an identity sentinel instead give the compared formal's "
        "name or the string None for null. Refuse Boolean-only checks."
    ),
    K.ENVELOPE: (
        "Which one to five concrete project classes cover all normal return values "
        "across this factory and its helpers? Include all actual alternatives. Give "
        "qualified names only."
    ),
}
LIMITS = {K.ENVELOPE: 12, K.NORMAL: 10, K.MAP: 10, K.FIELD: 10, K.PREFIX: 10}
SENTINEL = (
    "Cross-function OnNormalReturn. The producer may return one of its formal "
    "arguments unchanged on a miss. Follow this actual caller, omitted Boolean "
    "defaults, tuple construction or unpack and the identity guard. Which formal "
    "is the fallback? Is its object excluded by the caller on every normal return "
    "of the caller? Return "
    '{"formal":"name","index":1,"sentinel":"symbol","excluded":true} where index '
    "is the tested zero-based tuple position, or -1 if the entire value is tested."
    " Use an empty sentinel and false if no such check. If unknown, return "
    '{"formal":"","index":-1,"sentinel":"","excluded":false}.'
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
                for q, sub, n in uses:
                    sites = [w for w in writers if w[0] != q]
                    if not sites:
                        continue
                    ismap = any(d for _, d, _ in sites)
                    if sub and not ismap:
                        continue
                    supports = tuple(dict.fromkeys(w for w, _, _ in sites))
                    if not ismap and not any(
                        isinstance(node, ast.Assign)
                        and isinstance(node.value, (ast.Call, ast.Name, ast.IfExp))
                        for _, _, node in sites
                    ):
                        continue
                    kind = K.MAP if ismap else K.FIELD
                    rank = 10 * int(sub) + 3 * len(supports) + 2 * int(isinstance(n, ast.Return))
                    yield Task(kind.value, q, key, supports[:5], clip(ast.unparse(n), 210), rank)

    def named_helpers(self, q, fs):
        relevant = sorted(fs, key=lambda s: (s not in self.callees[q], s))
        usage = sorted({u for u, _ in self.callers[q]})
        return tuple(dict.fromkeys([*relevant[:2], *usage[:2]]))

    def families(self):
        for q, nodes in self.nodes.items():
            f = self.lens.defs[q]
            returns = [n.value for n in nodes if isinstance(n, ast.Return)]
            # A locally constructed literal or primitive is handled by the structural pass.
            if not returns or all(local_shape(expr, nodes) for expr in returns):
                continue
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
            if not refs:
                continue
            if not any(isinstance(v, (ast.Call, ast.IfExp, ast.Name)) for v in returns):
                continue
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
            related = self.named_helpers(q, helper)
            if not related or (not helper and not direct and len(refs) < 2):
                continue
            # Skip a local one-constructor wrapper with no other return possibility.
            if not helper and len(returns) == len(direct) == 1:
                continue
            rank = 4 * int(bool(direct)) + 3 * int(len(returns) > 1) + min(len(refs), 5)
            yield Task(K.ENVELOPE.value, q, "return", related, compact(sorted(refs)[:12]), rank)

    def normal(self):
        for q, nodes in self.nodes.items():
            if not self.callers[q] or not any(isinstance(n, ast.Raise) for n in nodes):
                continue
            fn = self.lens.defs[q]
            formals = set(params(fn.node))
            returns = {
                n.value.id
                for n in nodes
                if isinstance(n, ast.Return) and isinstance(n.value, ast.Name)
            }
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
            for n in nodes:
                if not isinstance(n, ast.Call) or dotted(n.func) != "getattr" or len(n.args) < 2:
                    continue
                pattern = prefix(n.args[1])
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

    def sentinel(self):
        for q, nodes in self.nodes.items():
            fn = self.lens.defs[q]
            if not fn.owner:
                continue
            flags = [
                x
                for x in fn.node.args.defaults
                if isinstance(x, ast.Constant) and type(x.value) is bool
            ]
            if len(flags) < 2:
                continue
            formals = set(params(fn.node)) - {first(fn.node)}
            possible = {
                n.value.id
                for n in nodes
                if isinstance(n, ast.Return) and isinstance(n.value, ast.Name)
            } & formals
            if not possible or not any(isinstance(n, ast.Return) for n in nodes):
                continue
            if not any(isinstance(n, ast.Tuple) for n in nodes):
                continue
            seen = set()
            for caller, call in self.callers[q]:
                if caller in seen:
                    continue
                if not any(k.arg in possible for k in call.keywords):
                    continue
                guards = [
                    n
                    for n in self.nodes[caller]
                    if isinstance(n, ast.Compare)
                    and any(isinstance(o, (ast.Is, ast.IsNot)) for o in n.ops)
                ]
                if not guards:
                    continue
                seen.add(caller)
                yield Task(
                    "sentinel", q, "return", (caller,), clip(ast.unparse(call), 200), len(guards)
                )

    def tasks(self):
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
        limits = {k.value: n for k, n in LIMITS.items()} | {"sentinel": 12}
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


def skeleton(lens, symbol):
    cls = lens.classes[symbol]
    lines = []
    for s in cls.body:
        if isinstance(s, ast.Assign):
            lines.append(clip(ast.unparse(s), 175))
        elif isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines.append(s.name + "(" + ast.unparse(s.args) + ")")
    return [symbol, list(lens.parents.get(symbol, ())), take(lines, 520)]


def region(fn, needle, limit):
    src = body(fn, 150000)
    if len(src) <= limit:
        return src
    lines = src.splitlines()
    chosen = [lines[0]]
    keep = set()
    for index, line in enumerate(lines[1:], 1):
        if needle in line or any(k in line for k in ("return ", "raise ", " is ", ".register(")):
            keep.update(range(max(1, index - 1), index + 1))
    selected = sorted(keep)
    if sum(len(lines[i]) for i in selected) < limit // 2:
        return clip(src, limit)
    last = 0
    for i in selected:
        if last + 1 != i:
            chosen.append("    ...")
        chosen.append(lines[i])
        last = i
    return clip("\n".join(chosen), limit)


def job(d, t):
    lens = d.prod
    f = lens.defs[t.scope]
    related = []
    sentinel = t.kind == "sentinel"
    for q in t.related:
        if q in lens.classes:
            related.append(skeleton(lens, q))
        else:
            related.append(
                [
                    q,
                    region(
                        lens.defs[q],
                        t.subject if t.kind in (K.MAP.value, K.FIELD.value) else f.short,
                        1350 if sentinel else 800,
                    ),
                ]
            )
    if not related:
        raise ValueError("Requires a second scope")
    evidence = dict(
        scope=t.scope,
        focus=t.focus,
        program=region(f, t.subject, 3100 if sentinel else 1850),
        related=take(related, 1700 if sentinel else 2150),
        enclosing=skeleton(lens, f.owner) if f.owner else [],
    )
    if not evidence["related"]:
        raise ValueError("Context outside envelope")
    if sentinel:
        return d.book.job("sentinel", dict(task=SENTINEL, **evidence), tokens=192)
    kind = K(t.kind)
    instruction = (
        INSTRUCTIONS[kind]
        + ' Use {"members":["symbol1","symbol2"]} or {"members":[]} to abstain. No other keys.'
    )
    evidence.update(task=instruction, family=kind.value, subject=t.subject)
    if kind in (K.MAP, K.FIELD):
        evidence["writes"] = take(
            lens.find_attr_writers(t.subject), max(0, 5750 - len(compact(evidence)))
        )[:8]
    return d.book.job("contracts", evidence, tokens=512)


def answer(t, envelope):
    task = K(t.kind)
    data = decode(envelope, ["members"])
    if data is None or type(data["members"]) is not list:
        return None, "schema"
    if not data["members"]:
        return None, "abstain"
    try:
        q = ContractQuery(t.scope, task, t.subject, tuple(data["members"]))
    except (TypeError, ValueError):
        return None, "schema"
    if (task is K.ENVELOPE and len(q.members) > 5) or (task is K.NORMAL and len(q.members) != 1):
        return None, "cardinality"
    return q, "request"
