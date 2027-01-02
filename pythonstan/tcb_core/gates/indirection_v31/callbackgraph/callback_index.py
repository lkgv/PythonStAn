"""Signed lexical places and immutable call evidence for conditional callbacks."""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import NamedTuple

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import (
    Binder,
    Failure,
    Frame,
    Function,
    Keywords,
    Shape,
    need,
    possible,
    receipt,
    scalar,
)
from pythonstan.tcb_core.gates.indirection_v31.deferred_index import Index, Order
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Token,
    _span,
    first,
    ir,
    qlast,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.sketch_site_v31 import norm

__all__ = (
    "Binder",
    "Failure",
    "Frame",
    "Function",
    "Keywords",
    "Shape",
    "need",
    "possible",
    "receipt",
    "scalar",
    "Token",
    "_span",
    "first",
    "ir",
    "qlast",
    "terminal",
    "unique",
    "Candidate",
    "Step",
)

# All limits apply independently of project and evaluation.
MAX_PATH = 64
MAX_RESULTS = 4096
MAX_FRAMES = 64
MAX_ACTIVE = 28
MAX_PACKETS = 48
MAX_POS = 24
MAX_SOURCES = 96
MAX_DEPTH = 5
CHANNEL = "callbackgraph"


def join(*xs):
    return Token("proof", "chain").via(*xs)


def literal(val):
    return Token("literal", type(val).__name__, data=val)


def names(u):
    s = u.param_sig
    return (*s.posonly_params, *s.pos_or_kw_params) if s else ()


def contains(outer, inner):
    a, b, c, d = _span(outer)
    e, f, g, h = _span(inner)
    return (a, b) <= (e, f) and (g, h) <= (c, d)


def simple(x):
    return x.id if isinstance(x, ast.Name) else None


def own(node):
    pending = list(reversed(node.body))
    while pending:
        n = pending.pop()
        yield n
        if not isinstance(n, (ast.ClassDef, ast.AsyncFunctionDef, ast.FunctionDef, ast.Lambda)):
            pending.extend(reversed(list(ast.iter_child_nodes(n))))


@dataclass(frozen=True, eq=False, slots=True)
class Env:
    """The lexical closure and the currently bound operands of one activation."""

    unit: object
    outer: Env | None = None
    frame: Frame | None = None
    proof: Token = Token("proof", "entry")
    hint: Token | None = None


class Code(NamedTuple):
    lexical: Env | None = None
    receiver: Token | None = None
    prefix: Shape | None = None


class Creation(NamedTuple):
    host: Env
    op: object
    ctor: Env | None


class Place(NamedTuple):
    host: Env
    before: int


class SourceCall(NamedTuple):
    host: Env
    op: object
    fn: Token


class Application(NamedTuple):
    env: Env
    fn: Token
    op: object
    result: Token
    original: Token
    remaining: int


TEMP = re.compile(r"\$(tmp|ir|block|decorator)_(\d+)(?:_\d+)?")


def stable_path(w, proof):
    """Lexical alpha names for the few copy labels that still need temporaries."""
    ids = {}
    seen = set()
    c3 = {(p.site, p.symbol) for p in proof.path if p.operation == "receiver-c3"}
    for kind, sid, label in proof.path:
        if kind == "declaration" and (sid, label) in c3:
            continue
        need(sid in w.layout, "foreign_step")
        if kind in {
            "alias",
            "copy",
            "mapping-copy",
            "keyword-spread",
            "positional-spread",
            "operand",
        }:
            prefix, dot, leaf = label.rpartition(".")
            hit = TEMP.fullmatch(leaf)
            if hit:
                scope = prefix if dot else w.layout[sid][0].qualname
                pos = ids.setdefault((scope, leaf), len(ids))
                label = f"{prefix}{dot}$local_{hit[1]}_{pos}"
        need(not TEMP.search(label), "generated_label")
        event = Step(kind, sid, label)
        if event not in seen:
            seen.add(event)
            yield event


class Signed(Index):
    def path_budget(self, family):
        return MAX_PATH

    def admission(self, row):
        return native.reason(self.w, row)

    def __init__(self, w):
        super().__init__(w)
        self.native_binder = Binder(self.stats)
        self.canonical = Counter(norm(u.qualname) for u in self.w.units.values())
        self.reasons = Counter()
        self.stages = Counter()
        self._roots = {}
        self._active_relations = set()
        self._rows = {}
        self.applications = []
        self.deliveries = []
        self.app_sites = set()
        self._tree = {}
        self.formals = {}
        self.nodes = defaultdict(list)
        self.spans = defaultdict(list)
        self.by_unit = defaultdict(list)
        self.by_leaf = defaultdict(list)
        self.terminal_calls = []
        self.import_labels = defaultdict(set)
        self.hazards = defaultdict(set)
        self.rebound_attrs = defaultdict(set)
        self._init_views()

    def order(self, c, stack=()):
        # Only a direct class over an explicitly imported concrete stdlib
        # collection is eligible for a projected lookup. No external method
        # can be a callback, constructor or intermediate target.
        if c in self.classes and c not in self.mro:
            cls = self.classes[c]
            decl = self.declaration.get(c)
            if decl and decl.decorator_vars:
                # A stdlib comparison decorator returns its class unchanged.
                # Require a plain root class and a real comparison method.
                token = self.ordered_class(self.owner(cls), decl)
                if token:
                    order = Order((c, "builtins.object"), token.hop("receiver-c3", decl.stmt_id, c))
                    self.mro[c] = order
                    return order
        try:
            return super().order(c, stack)
        except Failure as exc:
            if c not in self.classes or exc.reason not in ("unknown_base", "external_base"):
                raise
        cls = self.classes[c]
        host = self.owner(cls)
        decl = self.declaration[c]
        need(
            len(decl.base_vars) == 1
            and host
            and not decl.decorator_vars
            and not decl.metaclass_var
            and not decl.keyword_vars,
            "unresolved_order",
        )
        base = self.read(self.source_ref(host), decl.base_vars[0], decl.stmt_id)
        need(
            base.kind == "stdlib"
            and base.name
            in {"collections.UserList", "collections.UserDict", "collections.UserString"},
            "unresolved_order",
        )
        ev = base.hop("stdlib-base", decl.stmt_id, base.name, "projected-stdlib-order")
        result = Order((c, base.name, "builtins.object"), ev.hop("receiver-c3", decl.stmt_id, c))
        self.mro[c] = result
        return result

    def ordered_class(self, u, decl):
        if not u or u.kind is not ir.ScopeKind.MODULE or u.qualname in self.star:
            return None
        if len(decl.decorator_vars) != 1 or decl.metaclass_var or decl.keyword_vars:
            return None
        cls = self.w.units.get(decl.child_scope_id)
        if not cls or cls.qualname not in self.classes:
            return None
        rows = self.writes.get((u.scope_id, decl.target_var), ())
        if len(rows) != 2 or rows[0] is not decl:
            return None
        if len(decl.base_vars) > 1:
            return None
        if decl.base_vars:
            base = self.symbol(u, decl.base_vars[0], decl.stmt_id)
            if not base or base.kind != "builtin" or base.name != "object":
                return None
        op = rows[-1]
        if (
            not terminal(op)
            or op.func_var != decl.decorator_vars[0]
            or op.pos_args != ((op.target, False),)
            or op.kw_args
        ):
            return None
        if not any(
            self.w.index.direct(cls.qualname, k) for k in ("__lt__", "__le__", "__gt__", "__ge__")
        ):
            return None
        try:
            act = self.read(self.source_ref(u), op.func_var, decl.stmt_id)
        except Failure:
            return None
        if act.kind != "stdlib" or act.name != "functools.total_ordering":
            return None
        return (
            Token("class", cls.qualname)
            .via(act)
            .hop("declaration", decl.stmt_id, cls.qualname)
            .hop("class-identity", op.stmt_id, act.name)
        )

    def _symbol(self, u, raw, before, d):
        rows = self.writes.get((u.scope_id, raw), ())
        if (
            len(rows) == 2
            and isinstance(rows[0], ir.IRClassDef)
            and (before is None or self.pos[rows[-1].stmt_id] < self.pos[before])
        ):
            value = self.ordered_class(u, rows[0])
            if value:
                return value
        return super()._symbol(u, raw, before, d)

    def _init_views(self):
        for mod, tree in self.lens.modules.items():
            for n in ast.walk(tree):
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    self.nodes[mod, _span(n)].append(n)
                if isinstance(n, (ast.Global, ast.Nonlocal)):
                    self.hazards[mod].update(n.names)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Del):
                    self.hazards[mod].add(n.id)
                if isinstance(n, ast.Attribute) and isinstance(n.ctx, (ast.Store, ast.Del)):
                    if isinstance(n.value, ast.Name):
                        self.rebound_attrs[mod, n.value.id].add(n.attr)
        for q, u in self.known.items():
            self.formals[u.scope_id] = dict(u.param_sig.default_init_vars) if u.param_sig else {}
            decl = self.declaration.get(q)
            if isinstance(decl, ir.IRFuncDef):
                n = unique(self.nodes.get((u.module_qualname, _span(decl)), ()))
                if n and n.name == decl.target_var:
                    self._tree[u.scope_id] = n
                    if decl.decorator_vars:
                        owner = self.owner(u)
                        if owner:
                            try:
                                self.app_sites.update(
                                    x.stmt_id for x in self.decorations(owner, decl)
                                )
                            except Failure:
                                self.stats["unusable_decorator_layout"] += 1
            for st in u.stmts:
                if st.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                if (
                    isinstance(
                        st,
                        (
                            ir.IRCallStmt,
                            ir.IRLoadAttr,
                            ir.IRStoreAttr,
                            ir.IRJumpCond,
                            ir.IRReturnStmt,
                            ir.IRStoreSubscr,
                            ir.IRCopyVar,
                            ir.IRLoadSubscr,
                            ir.IRAllocObj,
                        ),
                    )
                    or type(st).__name__ == "IRUnaryOp"
                ):
                    self.spans[u.scope_id, _span(st)].append(st)
        for u, op in self.calls:
            if op.stmt_id in self.app_sites:
                continue
            n = self.call(u, op)
            if not n:
                continue
            self.terminal_calls.append((u, op))
            self.by_unit[u.scope_id].append(op)
            leaf = n.func.attr if isinstance(n.func, ast.Attribute) else simple(n.func)
            if leaf:
                self.by_leaf[leaf].append((u, op))
        # Names only narrow the search. Every accepted producer is independently resolved.
        for label, rows in self.imports.items():
            if not label or label == "*":
                continue
            self.import_labels[label].update(op.target_var for _, op in rows)
        for u in self.known.values():
            for st in u.stmts:
                if (
                    isinstance(st, ir.IRCopyVar)
                    and not st.may_read_unbound
                    and not st.target.startswith("$")
                ):
                    self.import_labels[st.source].add(st.target)
                if isinstance(st, ir.IRLoadAttr) and not st.target.startswith("$"):
                    self.import_labels[st.attr_name].add(st.target)
        self.stats.update(
            source_calls=len(self.terminal_calls), decorator_applications=len(self.app_sites)
        )

    def decorations(self, u, decl):
        n = decl.target_var
        seq = []
        start = self.pos[decl.stmt_id] + 1
        for off, raw in enumerate(reversed(decl.decorator_vars)):
            need(start + off < len(u.stmts), "decorator_layout")
            op = u.stmts[start + off]
            need(
                terminal(op)
                and op.func_var == raw
                and op.pos_args == ((n, False),)
                and not op.kw_args
                and op.target
                and op.stmt_id not in u.compiler_only_dispatch_ids,
                "decorator_layout",
            )
            seq.append(op)
            n = op.target
        need(n == decl.target_var, "decorator_result")
        return tuple(seq)

    def records(self, u, n, kind=None):
        ops = self.spans.get((u.scope_id, _span(n)), ())
        return [x for x in ops if kind is None or isinstance(x, kind)]

    def site(self, u, n, kind):
        val = unique(self.records(u, n, kind))
        need(val, "unlinked_syntax")
        return val

    def tree(self, u):
        n = self._tree.get(u.scope_id)
        need(n, "unlinked_body")
        return n

    def source_ref(self, u):
        need(u and self.known.get(u.qualname) is u, "ambiguous_unit")
        if u.scope_id not in self._roots:
            self._roots[u.scope_id] = Env(u)
        return self._roots[u.scope_id]

    def owner_env(self, env, host):
        cursor = env
        while cursor:
            if cursor.unit is host:
                return cursor
            cursor = cursor.outer
        return self.source_ref(host)

    def body(self, name):
        u = self.known.get(name)
        decl = self.declaration.get(name)
        need(
            u
            and isinstance(decl, ir.IRFuncDef)
            and u.param_sig
            and u.kind is ir.ScopeKind.FUNCTION,
            "unsigned_function",
        )
        need(self.tree(u).name == decl.target_var, "unsigned_function")
        return u

    def lexical(self, env, raw, before):
        u = env.unit
        host = self.scope(u, raw)
        need(host and self.known.get(host.qualname) is host, "foreign_origin")
        if host is not u:
            # A variable with no activation may still denote a signed global.
            if host.kind is ir.ScopeKind.CLASS:
                raise Failure("implicit_class_scope")
            env = self.owner_env(env, host)
            before = None
        need(
            raw not in self.hazards.get(host.module_qualname, ()) or raw.startswith("$"),
            "unstable_source",
        )
        return env, before

    def rooted(self, u, raw, before):
        rows = self.writes.get((u.scope_id, raw), ())
        need(len(rows) == 1, "ambiguous_source")
        op = rows[0]
        need(before is None or self.pos[op.stmt_id] < self.pos[before], "nondominating_source")
        need(op.stmt_id not in u.compiler_only_dispatch_ids, "generated_source")
        if u.kind is ir.ScopeKind.MODULE and u.qualname in self.star:
            need(
                not any(self.pos[x.stmt_id] > self.pos[op.stmt_id] for x in self.star[u.qualname]),
                "wildcard_source",
            )
        return op

    def builtin(self, u, raw, before=None):
        host = self.scope(u, raw)
        return bool(
            host
            and host.kind is ir.ScopeKind.MODULE
            and host.qualname not in self.star
            and raw not in self.hazards.get(host.module_qualname, ())
            and not self.writes.get((host.scope_id, raw))
        )

    def labels(self, label):
        labels = {label}
        for _ in range(3):
            more = {alias for x in labels for alias in self.import_labels.get(x, ())}
            if not more - labels:
                break
            if len(labels | more) > MAX_SOURCES:
                break
            labels.update(more)
        return tuple(sorted(labels))

    def possible_calls(self, label):
        seen = set()
        for name in self.labels(label):
            for u, op in self.by_leaf.get(name, ()):
                if op.stmt_id in seen:
                    continue
                seen.add(op.stmt_id)
                yield u, op

    def block(self, stage, error):
        self.stats["contradiction" if error.contradiction else "unsupported"] += 1
        self.reasons[error.reason] += 1
        self.stages[stage] += 1

    def append(self, u, op, target, proof, family):
        need(terminal(op) and self.call(u, op), "consumer_not_call")
        need(self.known.get(u.qualname) is u and self.body(target), "unsigned_target")
        need(
            self.canonical[norm(u.qualname)] == self.canonical[norm(target)] == 1,
            "ambiguous_normalized_symbol",
        )
        need(
            not any(
                x.operation in ("possible-bind", "open-arity", "open-bind", "assume-empty")
                for x in proof.path
            ),
            "incomplete_signature",
        )
        need(
            not set(proof.gaps).intersection(
                {"open-positional", "open-keywords", "unproved-starred", "unproved-mapping"}
            ),
            "incomplete_aggregate",
        )
        path = tuple(stable_path(self.w, proof))
        self.stats["candidate_paths"] += 1
        self.stats["longest"] = max(self.stats["longest"], len(path))
        if len(path) > self.path_budget(family):
            self.stats["path_limit"] += 1
            return False
        gaps = tuple(sorted(set(proof.gaps) | {"host-activation", "callback-delivery"}))
        family = "callback." + family
        row = Candidate(u.qualname, target, _span(op), op.stmt_id, family, "structural", path, gaps)
        problem = self.admission(row)
        need(not problem, "rejected_" + str(problem))
        if len(path) > MAX_PATH:
            self.stats["extended_paths"] += 1
        need(native.signed_target(row), "unsigned_target")
        key = row.caller, row.span, row.target, row.family
        self.stats["accepted_paths"] += 1
        if key in self._rows:
            prev = self._rows[key]
            self.stats["alternate_paths"] += 1
            if self.rank(prev) <= self.rank(row):
                return True
        elif len(self._rows) >= MAX_RESULTS:
            self.stats["enumeration_limit"] += 1
            return True
        self._rows[key] = row
        return True

    def rank(self, row):
        # All decisions are static. Prefer fully supplied public and local packets.
        return (
            "virtual-entry" in row.gaps,
            "existential-arguments" in row.gaps,
            len(row.gaps),
            len(row.path),
            row.path,
            row.gaps,
        )
