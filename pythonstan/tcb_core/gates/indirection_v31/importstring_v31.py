"""Proofs of possible terminal calls after symbolic imports.

Consumes only a signed source World. Tokens, argument packets and receiver
templates stay inside this search. No project imports, effects or lattice writes.
"""

from __future__ import annotations

import ast
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import NamedTuple

from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.indirection_v31.p03_support import Source, first, ids_of, unique
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import norm
from pythonstan.tcb_core.gates.witness_family_v31 import _public
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
    CallBindingError,
    KeywordExpansion,
    StarredArgument,
)

CHANNEL = "importstring"
QUALIFIED = re.compile(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*(?:\.|:)[a-zA-Z_]\w*")
MODULE = re.compile(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*")
STANDARD = frozenset({"pkgutil.resolve_name", "pydoc.locate"})
MODULE_LOADER = "importlib.import_module"
ENTRY_PARSE = "pkg_resources.EntryPoint.parse"
ENTRY_NEW = "importlib.metadata.EntryPoint"
EXTERNAL = frozenset(
    {
        "kombu.utils.imports.symbol_by_name",
        "django.utils.module_loading.import_string",
        "werkzeug.utils.import_string",
        "scrapy.utils.misc.load_object",
    }
)
BY_NAME = "kombu.utils.imports.symbol_by_name"
PIVOTS = STANDARD | EXTERNAL | {MODULE_LOADER, ENTRY_PARSE, ENTRY_NEW}


@dataclass(frozen=True, slots=True)
class Limits:
    level: int = 0
    callers: int = 3
    depth: int = 48
    hops: int = 16
    branches: int = 40
    contexts: int = 80
    arity: int = 96
    path: int = 64
    work: int = 20000
    carriers: int = 3


DISCOVERY = Limits(level=2)


@dataclass(frozen=True, slots=True)
class Proof:
    path: tuple[Step, ...] = ()
    gaps: tuple[str, ...] = ()

    def join(self, *parts, gaps=()):
        steps = list(self.path)
        missing = set(self.gaps).union(gaps)
        for p in parts:
            if p:
                steps.extend(p.path)
                missing.update(p.gaps)
        return Proof(tuple(dict.fromkeys(steps)), tuple(sorted(missing)))

    def at(self, st, op, text, *gaps):
        sid = st if isinstance(st, int) else st.stmt_id
        return self.join(Proof((Step(op, sid, str(text)),), tuple(gaps)))


class Value(NamedTuple):
    kind: str
    data: object = None
    p: Proof = Proof()

    def via(self, p):
        return self._replace(p=p.join(self.p))


@dataclass(frozen=True, eq=False, slots=True)
class Frame:
    u: ir.IRScopeUnit
    owner: str
    values: dict
    p: Proof
    parent: Frame | None = None
    call: ir.IRCallStmt | None = None


class Ref(NamedTuple):
    frame: Frame
    raw: str
    before: int | None


class Packet(NamedTuple):
    pos: tuple = ()
    kw: tuple = ()
    p: Proof = Proof()


class Entry(NamedTuple):
    u: ir.IRScopeUnit
    op: ir.IRCallStmt
    handler: Value


class Marker(NamedTuple):
    q: str
    p: Proof
    kind: str = "symbol"
    index: object = None


def key(q):
    return q.rsplit(".", 1)[-1]


def identity(row):
    return row.caller, row.span, row.target


def tier(row):
    gaps = set(row.gaps)
    if "object-activation" in gaps:
        return 2
    if {
        "initializer-template",
        "class-default",
        "external-packet",
        "external-parameter",
        "default-argument",
        "mapping-overlay",
        "input-condition",
        "attribute-source",
    } & gaps:
        return 1
    return 0


def valid(name):
    return _public(norm(name).replace(".<locals>.", ".nested."))


def literal_text(st):
    return st.lit_val if isinstance(st, ir.IRAssignConst) and type(st.lit_val) is str else None


class Index(Source):
    """Authenticate lexical imports, module attributes and direct helper calls."""

    def __init__(self, w, limits):
        super().__init__(w)
        self.count = self.stats
        self.limits = limits
        self.names = {}
        self._public_cache = {}
        for q, units in w.keys.items():
            normalized = norm(q)
            self.names[normalized] = (
                None if normalized in self.names or len(units) != 1 else self.known.get(q)
            )
        self.params = {u.scope_id: set(ids_of(u.param_sig)) for u in self.known.values()}
        self.pivots = []
        self.incoming = defaultdict(list)
        self.direct = {}
        self.seen = {}
        self.classes = w.classes
        self._cached_reads = {}
        self._conditional = {}
        self.callsite = {}
        self.all_methods = defaultdict(list)
        self.local_changes = defaultdict(list)
        self.mutations = set()
        self.in_scope_calls = defaultdict(list)
        for c, cls in self.classes.items():
            self.all_methods[c] = [
                w.units[x.child_scope_id]
                for x in cls.stmts
                if isinstance(x, ir.IRFuncDef) and x.child_scope_id in w.units
            ]
        for u in self.known.values():
            for st in u.stmts:
                if isinstance(st, ir.IRStoreSubscr):
                    self.local_changes[u.scope_id, st.base_var].append(st)
                if (
                    isinstance(st, ir.IRStoreSubscr)
                    or isinstance(st, ir.IRLoadAttr)
                    and st.attr_name
                    in {
                        "clear",
                        "update",
                        "pop",
                        "setdefault",
                        "__setitem__",
                        "__delitem__",
                        "append",
                        "extend",
                        "remove",
                        "discard",
                        "add",
                        "difference_update",
                    }
                ):
                    root = self.origin(u, st.base_var)
                    if root:
                        self.mutations.add((root.scope_id, st.base_var, u.scope_id))
        for u, st in self.calls:
            if len(self.call_spans.get((u.module_qualname, _span(st)), ())) != 1:
                continue
            self.in_scope_calls[u.scope_id].append(st)
            self.callsite[st.stmt_id] = st
            h = self.lexical(u, st.func_var, st.stmt_id)
            if not h:
                continue
            self.direct[st.stmt_id] = h
            if h.kind == "import" and h.data in PIVOTS:
                self.pivots.append(Entry(u, st, h))
            if h.kind in ("method", "function"):
                self.incoming[h.data].append(Entry(u, st, h))
        self.stats["dispatch_inputs"] = len(self.pivots)

    def parent_unit(self, u):
        return self.w.units.get(u.parent_scope_id)

    def owner(self, u):
        c = self.parent_unit(u)
        return c.qualname if c and c.qualname in self.classes else ""

    def public(self, u):
        if not u:
            return False
        if u.scope_id not in self._public_cache:
            self._public_cache[u.scope_id] = bool(
                self.names.get(norm(u.qualname)) is u
                and valid(u.qualname)
                and u.module_qualname not in self.wild
                and u.module_qualname not in self.w.tainted
            )
        return self._public_cache[u.scope_id]

    def transparent(self, mod, name):
        writes = self.writes.get((mod.scope_id, name), ())
        if len(writes) != 2:
            return None
        decl, apply = writes
        if (
            not isinstance(decl, ir.IRClassDef)
            or not isinstance(apply, ir.IRCallStmt)
            or decl.decorator_vars != (apply.func_var,)
            or apply.kw_args
            or apply.pos_args != ((name, False),)
        ):
            return None
        h = self.lexical(mod, apply.func_var, decl.stmt_id)
        if h and h.kind == "import" and h.data == "functools.total_ordering":
            return decl, h.p.at(apply, "ordering-decorator", h.data, "class-decoration")
        return None

    def native(self, q):
        v = self.names.get(norm(q))
        if not self.public(v):
            return None
        st = self.defs.get(v.scope_id)
        home = self.parent_unit(v)
        if not home or not self.public(home) or not isinstance(st, (ir.IRFuncDef, ir.IRClassDef)):
            return None
        if (home.module_qualname, st.target_var) in self.unstable:
            return None
        if st.decorator_vars or self.defined(home, st.target_var) is not st:
            transparent = self.transparent(home, st.target_var)
            if not transparent or transparent[0] is not st:
                return None
        return v

    def method(self, owner, attr):
        m = self.w.member(owner, attr)
        if not m or m.binding not in ("bound", "instance", "method"):
            return None
        u = self.native(m.scope.qualname)
        return u if u and first(u) else None

    def origin(self, u, name):
        if not u:
            return None
        if (
            name in self.params.get(u.scope_id, ())
            or name in u.local_vars
            or self.writes.get((u.scope_id, name))
        ):
            return u
        if name in u.free_vars:
            at = self.parent_unit(u)
            while at:
                if name in self.params.get(at.scope_id, ()) or name in at.local_vars:
                    return at
                at = self.parent_unit(at)
            return None
        return self.mods.get(u.module_qualname)

    def lexical(self, u, name, before=None, depth=0):
        if depth > 10 or not name:
            return None
        home = self.origin(u, name)
        if not home or not self.public(home) or (home.module_qualname, name) in self.unstable:
            return None
        local = u is home
        if name in self.params.get(home.scope_id, ()):
            if (
                local
                and name == first(home)
                and self.owner(home)
                and not self.written(home, name, before)
            ):
                return Value("self", self.owner(home))
            return None
        cache = home.scope_id, name, before if local else None
        if cache not in self.seen:
            self.seen[cache] = None
            self.seen[cache] = self._resolve(home, name, before if local else None, depth)
        return self.seen[cache]

    def _resolve(self, u, name, before, depth):
        src = self.defined(u, name)
        if not src:
            transparent = self.transparent(u, name)
            if transparent and (
                before is None or self.pos[self.writes[u.scope_id, name][-1].stmt_id] < self.pos[before]
            ):
                decl, p = transparent
                unit = self.w.units.get(decl.child_scope_id)
                if self.public(unit):
                    return Value("class", unit.qualname, p.at(decl, "declaration", unit.qualname))
            if (
                not self.writes.get((u.scope_id, name))
                and name in ("getattr", "dict", "tuple", "set", "list")
                and u.kind is ir.ScopeKind.MODULE
            ):
                return Value("builtin", name)
            return None
        if before is not None and self.pos[src.stmt_id] >= self.pos[before]:
            return None
        if isinstance(src, ir.IRCopyVar):
            x = self.lexical(u, src.source, src.stmt_id, depth + 1)
            if x:
                return x._replace(p=x.p.at(src, "alias", name))
        elif isinstance(src, ir.IRImportStmt):
            if src.relative_level:
                if u.kind is not ir.ScopeKind.MODULE:
                    return None
                q = self.lens.imports.get(u.module_qualname, {}).get(name)
            else:
                q = src.module_qualname
                if src.imported_symbol:
                    q += "." + src.imported_symbol
                elif name == q.partition(".")[0]:
                    q = name
            if not q or "*" in q:
                return None
            p = Proof().at(src, "import", q)
            mod = self.names.get(norm(q))
            if mod and mod.kind is ir.ScopeKind.MODULE:
                return Value("module", mod.qualname, p) if self.public(mod) else None
            parent, _, leaf = q.rpartition(".")
            if parent in self.mods or "src." + parent in self.mods:
                unit = self.names.get(norm(parent))
                x = self.lexical(unit, leaf, None, depth + 1) if unit else None
                return x.via(p) if x else None
            if any(
                prefix in self.mods or "src." + prefix in self.mods
                for prefix in (q.partition(".")[0], q)
            ):
                return None
            return Value("import", q, p)
        elif isinstance(src, (ir.IRClassDef, ir.IRFuncDef)):
            fn = self.w.units.get(src.child_scope_id)
            if fn and self.native(fn.qualname) is fn:
                flavor = "class" if isinstance(src, ir.IRClassDef) else "function"
                return Value(flavor, fn.qualname, Proof().at(src, "declaration", fn.qualname))
        elif isinstance(src, ir.IRLoadAttr):
            base = self.lexical(u, src.base_var, src.stmt_id, depth + 1)
            if not base:
                return None
            attr = src.attr_name
            label = base.data + "." + attr
            p = base.p.at(src, "attribute", label)
            if base.kind == "import":
                return Value("import", label, p)
            if base.kind == "module":
                v = self.lexical(self.mods.get(base.data), attr, None, depth + 1)
                if v:
                    return v.via(p)
            if base.kind in ("self", "class"):
                fn = self.method(base.data, attr)
                if fn:
                    kind = "method" if base.kind == "self" else "unbound"
                    return Value(kind, fn.qualname, p.at(self.defs[fn.scope_id], "member", fn.qualname))
        return None


class Refusal(Exception):
    """A path-local missing source witness or a known contradiction."""


class Bind(Index):
    def reject(self, why):
        self.stats[why] += 1
        raise Refusal(why)

    def _pack_arguments(self, packet, back):
        mark = back.mark
        pos = []
        kw = []
        for x in packet.pos:
            if x.kind == "spread":
                pos.append(StarredArgument(tuple(mark(z) for z in x.data)))
            else:
                pos.append(mark(x))
        for k, x in packet.kw:
            if k is None:
                kw.append(KeywordExpansion(tuple((name, mark(z)) for name, z in x.data)))
            else:
                kw.append((k, mark(x)))
        if len(back) > self.limits.arity:
            self.reject("arity_limit")
        return CallArguments(tuple(pos), tuple(kw))

    def complete(self, u, packet, p, at, operation, receiver=None, parent=None):
        if not u or not u.param_sig or not self.public(u):
            self.reject("unsigned_function")
        s = u.param_sig
        back = OperandLinks()
        mark = back.mark

        p = p.join(packet.p)
        operands = self._pack_arguments(packet, back)
        owner = self.parent_unit(u)
        decl = self.defs.get(u.scope_id)
        if not decl or not owner:
            self.reject("missing_declaration")
        defaults = {}
        default_frame = Frame(owner, "", {}, Proof())
        for name, raw in s.default_init_vars:
            value = Value(
                "ref",
                Ref(default_frame, raw, decl.stmt_id),
                Proof().at(decl, "formal-default", name, "default-argument"),
            )
            defaults[raw] = mark(value)
        this = mark(receiver) if receiver is not None else None
        self.stats["native_binds"] += 1
        answer = self.binder.bind_call_arguments(s, operands, defaults, bound_self=this)
        if not isinstance(answer, BindingPlan):
            self.stats["failed_binds"] += 1
            if isinstance(answer, CallBindingError):
                self.stats["binding_" + answer.kind.value] += 1
                if "existential-arguments" in p.gaps:
                    self.stats["open_conflict_rejected"] += 1
                self.reject("rejected_arity")
            self.reject("unresolved_arity")
        self.stats["native_success"] += 1
        values = dict(back.named(answer.named))
        if answer.varargs:
            name, xs = answer.varargs
            values[name] = Value("tuple", back.positional(xs))
        if answer.kwargs:
            name, xs = answer.kwargs
            values[name] = Value("map", back.named(xs))
        site = at if isinstance(at, int) else at.stmt_id
        names = tuple(k for k, x in packet.kw if k is not None) + tuple(
            k for k0, x in packet.kw if k0 is None for k, _ in x.data
        )
        n_pos = sum(len(x.data) if x.kind == "spread" else 1 for x in packet.pos)
        p = p.at(site, "shape", str(n_pos) + "+" + ",".join(names))
        p = p.at(site, operation, u.qualname)
        cls = receiver.data if receiver and receiver.kind == "self" else self.owner(u)
        return Frame(u, cls, values, p, parent, at if parent else None)

    def template(self, u, *, owner=None, initial=False, packet=None):
        if not self.public(u):
            self.reject("unsigned_template")
        if u.kind is ir.ScopeKind.MODULE:
            return Frame(u, "", {}, Proof(gaps=("module-activation",)))
        if u.kind is not ir.ScopeKind.FUNCTION or not u.param_sig:
            self.reject("unsupported_template")
        decl = self.defs.get(u.scope_id)
        if not decl or decl.is_generator or decl.is_async:
            self.reject("unsupported_template")
        cls = owner or self.owner(u)
        if decl.decorator_vars:
            m = self.w.member(cls, key(u.qualname)) if cls else None
            if not m or m.binding != "property" or m.scope is not u:
                self.reject("decorated_template")
        if cls and (not first(u) or not self.w.order(cls)):
            self.reject("foreign_receiver")
        site = decl.stmt_id
        s = u.param_sig
        p = Proof().at(
            site,
            "initializer-entry" if initial else "entry-template",
            u.qualname,
            "initializer-template" if initial else "external-entry",
        )
        if decl.decorator_vars:
            p = p.at(site, "property-entry", u.qualname, "property-activation")
        receiver = Value("self", cls) if cls else None
        if cls:
            p = p.at(site, "owner", cls, "receiver-identity")
            owner = self.classes[cls]
            if self.lens.classes[cls].decorator_list:
                p = p.at(self.defs[owner.scope_id], "owner-decoration", cls, "owner-decoration")
        pos = []
        kw = []
        defaults = dict(s.default_init_vars)
        names = (*s.posonly_params, *s.pos_or_kw_params)[int(bool(cls)) :]
        for x in names:
            if x not in defaults:
                pos.append(Value("unknown", x, Proof().at(site, "formal", x, "external-parameter")))
        for x in s.kwonly_params:
            if x not in defaults:
                kw.append((x, Value("unknown", x, Proof().at(site, "formal", x, "external-parameter"))))
        if packet:
            n, keys = packet
            if n:
                if not s.vararg_name:
                    self.reject("missing_vararg")
                for x in names[len(pos) :]:
                    pos.append(Value("unknown", x, Proof().at(site, "formal", x, "external-parameter")))
                pos.extend([Value("unknown")] * n)
            if keys:
                if not s.kwarg_name or set(keys) & set((*s.pos_or_kw_params, *s.kwonly_params)):
                    self.reject("excluded_key")
                kw.extend((x, Value("unknown")) for x in keys)
        f = self.complete(u, Packet(tuple(pos), tuple(kw)), p, site, "entry-shape", receiver)
        for name, kind in ((s.vararg_name, "positional"), (s.kwarg_name, "keywords")):
            if not name:
                continue
            raw = f.values[name]
            desc = (
                str(len(raw.data))
                if kind == "positional"
                else "{" + ",".join(k for k, _ in raw.data) + "}"
            )
            witness = Proof().at(
                site, kind + "-witness", desc, "external-packet", "existential-arguments", "open-" + kind
            )
            f.values[name] = raw.via(witness)
        self.stats["external_templates"] += 1
        return f

    def value_at(self, f, raw, before):
        return Value("ref", Ref(f, raw, before))

    def owner_frame(self, f, u):
        while f:
            if f.u is u:
                return f
            f = f.parent
        if u and u.kind is ir.ScopeKind.MODULE:
            return Frame(u, "", {}, Proof())
        return None

    def inline(self, f, op, raw, kind):
        u = f.u
        src = self.defined(u, raw)
        before = op.stmt_id
        if (
            not isinstance(src, ir.IRAllocObj)
            or src.alloc_kind != kind
            or self.pos[src.stmt_id] >= self.pos[before]
        ):
            self.reject("unresolved_arity")
        p = Proof().at(src, "argument-shape", kind)
        vs = tuple(self.value_at(f, x, src.stmt_id) for x in src.elem_vars)
        if kind == "tuple":
            return Value("tuple", vs, p)
        syntax = self.call(u, op)
        if (
            not raw.startswith("$")
            or not syntax
            or self.uses[u.scope_id, raw] != [op]
            or not any(
                k.arg is None and isinstance(k.value, ast.Dict) and _span(k.value) == _span(src)
                for k in syntax.keywords
            )
            or len(src.key_vars) != len(vs)
        ):
            self.reject("unresolved_arity")
        keys = tuple(literal_text(self.defined(u, x)) for x in src.key_vars)
        if any(k is None for k in keys):
            self.reject("invalid_spread")
        return Value("map", tuple(dict(zip(keys, vs)).items()), p)

    def unpack(self, f, op, raw, kind):
        u = f.u
        if raw not in f.values or self.written(u, raw, op.stmt_id):
            return self.inline(f, op, raw, "tuple" if kind == "tuple" else "dict")
        v = f.values[raw]
        if v.kind != kind:
            self.reject("unresolved_arity")
        if kind == "tuple":
            return v
        table = dict(v.data)
        p = v.p
        for use in self.uses[u.scope_id, raw]:
            if self.pos[use.stmt_id] >= self.pos[op.stmt_id]:
                continue
            if isinstance(use, ir.IRStoreSubscr) and use.base_var == raw and use.value_var != raw:
                name = literal_text(self.defined(u, use.index_var))
                if name is None:
                    self.reject("mutable_keywords")
                table[name] = self.value_at(f, use.value_var, use.stmt_id)
                p = p.at(use, "keyword-store", name)
            elif isinstance(use, ir.IRLoadAttr) and use.base_var == raw and use.attr_name == "get":
                calls = self.uses[u.scope_id, use.target]
                if not calls or any(
                    not isinstance(c, ir.IRCallStmt) or c.func_var != use.target for c in calls
                ):
                    self.reject("mutable_keywords")
            elif isinstance(use, ir.IRCallStmt) and any(k is None and x == raw for k, x in use.kw_args):
                if any(x == raw for x, _ in use.pos_args) or any(
                    x == raw and k is not None for k, x in use.kw_args
                ):
                    self.reject("mutable_keywords")
            else:
                self.reject("mutable_keywords")
        return Value("map", tuple(table.items()), p)

    def arguments(self, f, op, overrides=None):
        if op.stmt_id not in self.callsite:
            self.reject("not_source_call")
        pos = []
        kw = []
        p = Proof()

        def get(raw):
            return (
                overrides[raw] if overrides and raw in overrides else self.value_at(f, raw, op.stmt_id)
            )

        for raw, star in op.pos_args:
            if star:
                pack = self.unpack(f, op, raw, "tuple")
                p = p.join(pack.p).at(op, "forward-positional", len(pack.data))
                pos.append(Value("spread", pack.data))
            else:
                pos.append(get(raw))
        for name, raw in op.kw_args:
            if name is None:
                pack = self.unpack(f, op, raw, "map")
                p = p.join(pack.p).at(
                    op, "forward-keywords", "{" + ",".join(k for k, _ in pack.data) + "}"
                )
                kw.append((None, pack))
            else:
                kw.append((name, get(raw)))
        return Packet(tuple(pos), tuple(kw), p)

    def invoke(self, parent, op, h, *, override=None):
        u = self.native(h.data)
        if not u or u.kind is not ir.ScopeKind.FUNCTION:
            self.reject("invalid_helper")
        decl = self.defs[u.scope_id]
        if decl.is_async or decl.is_generator:
            self.reject("suspended_helper")
        receiver = None
        if h.kind == "method":
            if not parent.owner or self.method(parent.owner, key(h.data)) is not u:
                self.reject("redirected_helper")
            receiver = Value("self", parent.owner)
        return self.complete(
            u,
            self.arguments(parent, op, override),
            parent.p.join(h.p),
            op,
            "helper-bind",
            receiver,
            parent,
        )

    def activations(self, u, stack=()):
        if u.scope_id in stack:
            self.stats["recursive_entry"] += 1
            return
        if len(stack) > self.limits.callers:
            self.stats["caller_limit"] += 1
            return
        try:
            yield self.template(u)
        except Refusal:
            pass
        for route in self.incoming.get(u.qualname, ()):
            for parent in self.activations(route.u, (*stack, u.scope_id)):
                try:
                    yield self.invoke(parent, route.op, route.handler)
                except Refusal:
                    continue

    def initializer(self, cls):
        u = self.native(cls)
        if not u or u.kind is not ir.ScopeKind.CLASS or cls not in self.classes:
            self.reject("constructor_rejected")
        order = self.w.order(cls)
        if not order or any(
            c not in self.classes
            or not self.public(self.classes[c])
            or self.lens.classes[c].keywords
            or self.native(c) is not self.classes[c]
            or "__new__" in self.w.index.writes.get(c, ())
            for c in order
        ):
            self.reject("constructor_rejected")
        init = self.method(cls, "__init__")
        if not init or self.defs[init.scope_id].is_async or self.defs[init.scope_id].is_generator:
            self.reject("constructor_rejected")
        p = Proof().at(self.defs[u.scope_id], "constructor", cls, "construction")
        for c in order:
            if self.lens.classes[c].decorator_list:
                home, decl = self.w.definitions[c]
                p = p.join(self.transparent(home, decl.target_var)[1])
        if not self.w.lineage_ok(cls):
            p = p.join(gaps=("lineage-open",))
        return init, p.at(self.defs[init.scope_id], "initializer", init.qualname)


def test_bool(expr, name, value):
    """Interpret only pure identifier and literal tests. None means unsupported."""
    if isinstance(expr, ast.Name) and expr.id == name:
        return bool(value)
    if isinstance(expr, ast.Constant):
        return bool(expr.value)
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, ast.Not):
        result = test_bool(expr.operand, name, value)
        return None if result is None else not result
    if isinstance(expr, ast.BoolOp):
        use = isinstance(expr.op, ast.Or)
        for item in expr.values:
            result = test_bool(item, name, value)
            if result is None:
                return None
            if result is use:
                return use
        return not use
    if not isinstance(expr, ast.Compare) or len(expr.ops) != 1:
        return None
    op = expr.ops[0]
    left, right = expr.left, expr.comparators[0]
    if isinstance(right, ast.Name) and right.id == name and isinstance(left, ast.Constant):
        if type(value) is str and type(left.value) is str:
            if isinstance(op, ast.In):
                return left.value in value
            if isinstance(op, ast.NotIn):
                return left.value not in value
        left, right = right, left
    if not isinstance(left, ast.Name) or left.id != name or not isinstance(right, ast.Constant):
        return None
    if isinstance(op, ast.Is) and right.value is None:
        return value is None
    if isinstance(op, ast.IsNot) and right.value is None:
        return value is not None
    if isinstance(op, ast.Eq):
        return value == right.value
    if isinstance(op, ast.NotEq):
        return value != right.value
    return None


class Read(Bind):
    """Walk the exact argument references that reached one loader activation."""

    def material(self, v, d):
        if v.kind != "ref":
            return (v,)
        return tuple(x.via(v.p) for x in self.read(*v.data, d))

    def read(self, f, raw, before, d):
        if not f or not raw:
            return ()
        if d < 0:
            self.stats["depth_limit"] += 1
            return ()
        k = f, raw, before, d
        if k not in self._cached_reads:
            if len(self._cached_reads) >= self.limits.work:
                self.stats["work_limit"] += 1
                return ()
            self._cached_reads[k] = ()
            out = []
            try:
                for val in self._read(f, raw, before, d):
                    if len(out) >= self.limits.branches:
                        self.stats["width_limit"] += 1
                        break
                    out.append(val)
            except Refusal:
                pass
            self._cached_reads[k] = tuple(out)
        return self._cached_reads[k]

    def conditions(self, u):
        if u.scope_id not in self._conditional:
            items = []
            info = self.lens.defs.get(u.qualname)
            if info:
                for n in ast.walk(info.node):
                    if not isinstance(n, ast.If) or n.orelse:
                        continue
                    jumps = [s for s in u.stmts if isinstance(s, ir.IRJumpCond) and _span(s) == _span(n)]
                    if len(jumps) == 1:
                        items.append((n, jumps[0]))
            self._conditional[u.scope_id] = items
        return self._conditional[u.scope_id]

    def _read(self, f, raw, before, d):
        u = f.u
        home = self.origin(u, raw)
        if not self.public(home):
            return
        if home is not u:
            outer = self.owner_frame(f, home)
            if not outer:
                return
            if home.kind is ir.ScopeKind.MODULE:
                if self.defined(home, raw) is None:
                    return
                yield from self.read(outer, raw, None, d - 1)
            else:
                cur = f
                while cur.parent is not outer and cur.parent:
                    cur = cur.parent
                if not cur.call:
                    return
                for x in self.read(outer, raw, cur.call.stmt_id, d - 1):
                    yield x._replace(p=x.p.at(cur.call, "captured", raw, "closure-identity"))
            return
        writes = self.written(u, raw, before)
        if not writes:
            value = f.values.get(raw)
            if value:
                for x in self.material(value, d - 1):
                    p = x.p
                    if f.call:
                        p = p.at(f.call, "formal-transport", raw)
                    if x.kind == "unknown":
                        yield Value("selector", (), p)
                    else:
                        yield x._replace(p=p)
            return
        if raw in f.values:
            for node, jump in self.conditions(u):
                if all(node.lineno <= _span(z)[0] <= node.end_lineno for z in writes):
                    for x in self.material(f.values[raw], d - 1):
                        if x.kind in ("unknown", "selector"):
                            guards = () if x.kind == "unknown" else x.data
                            yield Value(
                                "selector",
                                (*guards, (node.test, raw, False)),
                                x.p.at(jump, "preserve-argument", raw, "input-condition"),
                            )
                        elif (
                            x.kind in ("class", "function")
                            and isinstance(node.test, ast.Compare)
                            and len(node.test.ops) == 1
                            and isinstance(node.test.ops[0], (ast.Is, ast.IsNot))
                            and isinstance(node.test.comparators[0], ast.Constant)
                            and node.test.comparators[0].value is None
                            and test_bool(node.test, raw, True) is False
                        ):
                            yield x._replace(p=x.p.at(jump, "preserve-symbol", raw))
                        elif x.kind == "literal" and test_bool(node.test, raw, x.data) is False:
                            yield x._replace(p=x.p.at(jump, "preserve-argument", raw))
                    return
        if len(writes) > 1 and raw.startswith("$"):
            if len(writes) == 2 and u.qualname in self.lens.defs:
                for cond in ast.walk(self.lens.defs[u.qualname].node):
                    if not isinstance(cond, ast.IfExp) or tuple(map(_span, writes)) != (
                        _span(cond.body),
                        _span(cond.orelse),
                    ):
                        continue
                    jump = unique(
                        [s for s in u.stmts if isinstance(s, ir.IRJumpCond) and _span(s) == _span(cond)]
                    )
                    names = {n.id for n in ast.walk(cond.test) if isinstance(n, ast.Name)}
                    if not jump or len(names) != 1:
                        return
                    name = next(iter(names))
                    for test in self.read(f, name, jump.stmt_id, d - 1):
                        if test.kind != "literal":
                            continue
                        pick = test_bool(cond.test, name, test.data)
                        if pick is None:
                            continue
                        for chosen in self.eval_stmt(f, writes[0 if pick else 1], d - 1):
                            yield chosen.via(test.p.at(jump, "conditional-default", str(pick)))
                    return
            for (module, span), nodes in self.bool_spans.items():
                if module != u.module_qualname or len(nodes) != 1:
                    continue
                node = nodes[0]
                if not isinstance(node.op, ast.Or) or len(writes) != len(node.values):
                    continue
                if tuple(map(_span, writes)) != tuple(map(_span, node.values)):
                    continue
                p = Proof()
                for i, st in enumerate(writes):
                    values = tuple(self.eval_stmt(f, st, d - 1))
                    success = False
                    for x in values:
                        if x.kind == "literal" and not x.data and i < len(writes) - 1:
                            p = p.join(x.p).at(st, "false-operand", i)
                            continue
                        if x.kind == "selector":
                            guards = x.data
                            if i < len(writes) - 1:
                                guards = (*guards, (ast.Name(id="arg"), "arg", True))
                            yield Value(
                                "selector", guards, p.join(x.p).at(st, "or-choice", i, "input-condition")
                            )
                        else:
                            success = True
                            yield x.via(p.at(st, "or-choice", i))
                    if success and values and all(x.kind != "selector" and bool(x.data) for x in values):
                        break
                    if not values:
                        break
                    selectors = [v for v in values if v.kind == "selector"]
                    if selectors:
                        feasible = next(
                            (
                                v
                                for v in selectors
                                if any(
                                    all(test_bool(expr, name, z) is need for expr, name, need in v.data)
                                    for z in (None, "", False)
                                )
                            ),
                            None,
                        )
                        if not feasible:
                            break
                        p = p.join(feasible.p).at(st, "conditional-fallback", i, "input-condition")
                return
            self.stats["ambiguous_temporary"] += 1
            return
        yield from self.eval_stmt(f, writes[-1], d - 1)

    def attr(self, f, st, obj, d):
        name = st.attr_name
        sid = st.stmt_id
        if obj.kind in ("unknown", "selector"):
            yield Value("selector", (), obj.p.at(st, "external-field", name, "attribute-source"))
            return
        if obj.kind == "object":
            recv = obj.data
            cls = recv.owner
        elif obj.kind == "self":
            recv = None
            cls = obj.data
        else:
            return
        order = self.w.order(cls)
        if not order:
            return
        p = obj.p.at(st, "field-read", cls + "." + name, "receiver-identity")
        if recv is None:
            cur = f
            while cur:
                if cur.owner == cls and key(cur.u.qualname) == "__init__":
                    recv = cur
                    break
                cur = cur.parent
        stores = []
        for owner in order:
            for fn, store in self.selfstores.get((owner, name), ()):
                if fn is f.u and self.pos[store.stmt_id] < self.pos[sid]:
                    stores.append((fn, store))
                elif key(fn.qualname) == "__init__":
                    if recv and recv.u is fn:
                        anchor = f
                        while anchor is not recv and anchor.parent is not recv:
                            anchor = anchor.parent
                        stop = sid if anchor is recv else anchor.call.stmt_id
                        if self.pos[store.stmt_id] >= self.pos[stop]:
                            continue
                    stores.append((fn, store))
                elif fn is not f.u:
                    self.stats["conflicting_field"] += 1
                    return
        if stores:
            if len(stores) != 1:
                self.stats["conflicting_field"] += 1
                return
            fn, store = stores[0]
            if fn is f.u:
                actual = f
            elif recv and recv.u is fn:
                actual = recv
            elif self.method(cls, "__init__") is fn and key(fn.qualname) == "__init__":
                actual = self.template(fn, owner=cls, initial=True)
            else:
                return
            q = actual.p.at(store, "field-write", cls + "." + name, "mutable-field")
            for v in self.read(actual, store.value_var, store.stmt_id, d - 1):
                yield v._replace(p=v.p.join(q, p))
            return
        for owner in order:
            unit = self.classes[owner]
            if name not in self.w.index.writes.get(owner, ()):
                continue
            src = self.defined(unit, name)
            if not isinstance(src, (ir.IRCopyVar, ir.IRAssignConst, ir.IRAllocObj)):
                yield Value("selector", (), p.at(st, "descriptor-value", name, "attribute-source"))
                return
            base = Frame(unit, owner, {}, Proof())
            for x in self.eval_stmt(base, src, d - 1):
                yield x._replace(
                    p=x.p.at(src, "class-default", owner + "." + name, "class-default").join(p)
                )
            return
        yield Value("selector", (), p.at(st, "external-field", name, "attribute-source"))

    def eval_stmt(self, f, st, d):
        if d < 0:
            self.stats["depth_limit"] += 1
            return
        u = f.u
        sid = st.stmt_id
        if isinstance(st, ir.IRAssignConst):
            if type(st.lit_val) in (bool, type(None), int, str):
                if type(st.lit_val) is str and len(st.lit_val) > 330:
                    return
                yield Value("literal", st.lit_val, Proof().at(st, "literal", repr(st.lit_val)))
        elif isinstance(st, ir.IRCopyVar):
            for x in self.read(f, st.source, sid, d - 1):
                yield x._replace(p=x.p.at(st, "copy", st.target))
        elif isinstance(st, ir.IRLoadAttr):
            for x in self.read(f, st.base_var, sid, d - 1):
                yield from self.attr(f, st, x, d - 1)
        elif isinstance(st, ir.IRCallStmt):
            yield from self.call_result(f, st, d - 1)
        elif isinstance(st, ir_ops.IRBinOp):
            if st.op.value == "+":
                left = literal_text(self.defined(u, st.left_var))
                if not left or not re.fullmatch(r"[a-zA-Z_][\w.-]*\s*=\s*", left):
                    return
                for x in self.read(f, st.right_var, sid, d - 1):
                    if x.kind == "literal" and type(x.data) is str:
                        yield Value("entry", x.data, x.p.at(st, "entry-prefix", left))
            elif st.op.value == "%":
                for x in self.read(f, st.left_var, sid, d - 1):
                    if x.kind == "literal" and type(x.data) is str and "%" not in x.data:
                        proof = self.mapping_proof(self.value_at(f, st.right_var, sid))
                        if proof:
                            yield x._replace(
                                p=x.p.join(proof).at(st, "constant-format", "percent", "mapping-format")
                            )
        elif isinstance(st, ir.IRAllocObj):
            if st.alloc_kind == "dict" and len(st.key_vars) == len(st.elem_vars):
                if len(st.key_vars) > self.limits.arity:
                    self.stats["table_limit"] += 1
                    return
                entries = {}
                for k, r in zip(st.key_vars, st.elem_vars):
                    s = self.defined(u, k)
                    name = literal_text(s)
                    if name is None or not name or name in entries:
                        return
                    entries[name] = self.value_at(f, r, sid).via(Proof().at(s, "entry-key", name))
                p = self.table_state(f, st, Proof().at(st, "table", st.target, "mutable-table"))
                yield Value("table", entries, p)
            elif st.alloc_kind in ("tuple", "list", "set"):
                if st.alloc_kind != "tuple":
                    self.no_known_mutation(u, st.target)
                yield Value(
                    "sequence",
                    tuple(self.value_at(f, x, sid) for x in st.elem_vars),
                    Proof().at(st, "collection", st.alloc_kind),
                )
        elif isinstance(st, ir.IRLoadSubscr):
            idx = self.defined(u, st.index_var)
            for x in self.read(f, st.base_var, sid, d - 1):
                if x.kind == "table":
                    for selector in self.read(f, st.index_var, sid, d - 1):
                        yield from self.select(x, selector, st, d - 1)
                elif (
                    x.kind == "sequence"
                    and isinstance(idx, ir.IRAssignConst)
                    and type(idx.lit_val) is int
                    and 0 <= idx.lit_val < len(x.data)
                ):
                    for item in self.material(x.data[idx.lit_val], d - 1):
                        yield item.via(x.p.at(st, "sequence-index", idx.lit_val))
        elif isinstance(st, ir_ops.IRUnaryOp) and st.op.value in ("iter_init", "iter_next"):
            for x in self.read(f, st.operand_var, sid, d - 1):
                if st.op.value == "iter_init" and x.kind == "sequence":
                    yield Value("iterator", x.data, x.p.at(st, "iterate", "elements", "iteration"))
                if st.op.value == "iter_next" and x.kind == "iterator":
                    for i, e in enumerate(x.data[: self.limits.branches]):
                        for y in self.material(e, d - 1):
                            yield y.via(x.p.at(st, "item", i))
        elif isinstance(st, (ir.IRClassDef, ir.IRFuncDef, ir.IRImportStmt)):
            val = self.lexical(u, st.target_var, None)
            if val:
                yield val

    def mapping_proof(self, x, d=0):
        if d > self.limits.depth:
            self.reject("depth_limit")
        if x.kind == "map":
            return x.p
        if x.kind != "ref":
            return None
        f, raw, before = x.data
        writes = self.written(f.u, raw, before)
        if not writes and raw in f.values:
            return self.mapping_proof(f.values[raw], d + 1)
        if len(writes) != 1:
            return None
        src = writes[0]
        if isinstance(src, ir.IRCopyVar):
            return self.mapping_proof(self.value_at(f, src.source, src.stmt_id), d + 1)
        if isinstance(src, ir.IRAllocObj) and src.alloc_kind == "dict":
            return Proof().at(src, "format-map", "literal")
        if isinstance(src, ir.IRCallStmt):
            handler = self.direct.get(src.stmt_id)
            if (
                handler
                and handler.kind == "builtin"
                and handler.data == "dict"
                and len(src.pos_args) <= 1
            ):
                return Proof().at(src, "format-map", "dict")
        return None

    def no_known_mutation(self, u, name, *, allow_overlay=False, seen=()):
        if name in seen or len(seen) > 8:
            self.reject("mutable_alias")
        if any(
            owner == u.scope_id and raw == name and (not allow_overlay or host != owner)
            for owner, raw, host in self.mutations
        ):
            self.reject("table_changed")
        for st in self.uses.get((u.scope_id, name), ()):
            if isinstance(st, ir.IRCopyVar):
                self.no_known_mutation(u, st.target, seen=(*seen, name))

    def table_state(self, f, st, p):
        u = f.u
        self.no_known_mutation(u, st.target, allow_overlay=True)
        if self.local_changes.get((u.scope_id, st.target)):
            self.reject("table_changed")
        for use in self.uses.get((u.scope_id, st.target), ()):
            if self.pos[use.stmt_id] <= self.pos[st.stmt_id]:
                continue
            if not isinstance(use, ir.IRLoadAttr):
                continue
            if use.attr_name in ("get", "copy", "keys", "items"):
                continue
            if use.attr_name != "update":
                self.reject("table_changed")
            calls = self.uses.get((u.scope_id, use.target), ())
            if not calls:
                self.reject("table_changed")
            for op in calls:
                if (
                    not isinstance(op, ir.IRCallStmt)
                    or op.func_var != use.target
                    or len(op.pos_args) != 1
                    or op.kw_args
                    or op.pos_args[0][1]
                ):
                    self.reject("table_changed")
                src = self.defined(u, op.pos_args[0][0])
                if not isinstance(src, ir.IRCallStmt):
                    self.reject("table_changed")
                h = self.direct.get(src.stmt_id)
                if not h or h.kind != "function":
                    self.reject("table_changed")
                fn = self.native(h.data)
                if not fn or not self.defs[fn.scope_id].is_generator or h.data not in self.lens.defs:
                    self.reject("table_changed")
                emitted = [
                    x.value
                    for x in ast.walk(self.lens.defs[h.data].node)
                    if isinstance(x, (ast.Yield, ast.YieldFrom))
                ]
                if not emitted or not all(
                    isinstance(x, ast.Tuple)
                    and len(x.elts) == 2
                    and all(isinstance(y, ast.Attribute) for y in x.elts)
                    for x in emitted
                ):
                    self.reject("table_changed")
                witness = self.complete(fn, self.arguments(f, src), p.join(h.p), src, "overlay-bind")
                p = witness.p.at(op, "registry-update", "mapping", "mapping-overlay")
        return p

    def select(self, table, arg, st, d):
        """Only a proved key may select a registry entry."""
        if arg.kind != "literal" or type(arg.data) is not str:
            self.stats["unresolved_selector"] += 1
            return
        if arg.data not in table.data:
            return
        self.stats["table_choices"] += 1
        for value in self.material(table.data[arg.data], d - 1):
            proof = value.p.join(table.p, arg.p).at(st, "select-key", arg.data)
            yield value._replace(p=proof)

    def call_result(self, f, op, d):
        u = f.u
        if op.stmt_id not in self.callsite:
            return
        h = self.direct.get(op.stmt_id)
        member = self.defined(u, op.func_var)
        if (
            isinstance(member, ir.IRLoadAttr)
            and member.attr_name == "get"
            and not op.kw_args
            and len(op.pos_args) in (1, 2)
            and not any(star for _, star in op.pos_args)
        ):
            for table in self.read(f, member.base_var, member.stmt_id, d - 1):
                if table.kind != "table":
                    continue
                for selector in self.read(f, op.pos_args[0][0], op.stmt_id, d - 1):
                    yield from self.select(table, selector, op, d - 1)
                    if (
                        len(op.pos_args) == 2
                        and selector.kind == "literal"
                        and selector.data not in table.data
                    ):
                        for x in self.read(f, op.pos_args[1][0], op.stmt_id, d - 1):
                            yield x.via(
                                table.p.join(selector.p).at(op, "registry-miss", str(selector.data))
                            )
        if (
            h
            and h.kind == "builtin"
            and h.data in ("set", "tuple", "list")
            and len(op.pos_args) == 1
            and not op.pos_args[0][1]
            and not op.kw_args
        ):
            for v in self.read(f, op.pos_args[0][0], op.stmt_id, d - 1):
                if v.kind == "sequence":
                    yield v._replace(p=v.p.at(op, "collection-copy", h.data))
            return
        if (
            h
            and h.kind == "builtin"
            and h.data == "dict"
            and len(op.pos_args) == 1
            and not op.pos_args[0][1]
        ):
            if any(
                k is not None or not isinstance(self.defined(u, r), ir.IRLoadAttr) for k, r in op.kw_args
            ):
                return
            for v in self.read(f, op.pos_args[0][0], op.stmt_id, d - 1):
                if v.kind != "table":
                    continue
                p = v.p.at(op, "registry-copy", "dict")
                if op.kw_args:
                    p = p.join(gaps=("mapping-overlay",))
                yield v._replace(p=self.table_state(f, op, p))
            return
        if (
            h
            and h.kind == "import"
            and h.data == "os.environ.get"
            and len(op.pos_args) == 1
            and not op.kw_args
            and not op.pos_args[0][1]
        ):
            yield Value("selector", (), h.p.at(op, "external-access", h.data, "environment"))
            return
        frames = []
        if h and h.kind == "class":
            init, p = self.initializer(h.data)
            a = self.complete(
                init,
                self.arguments(f, op),
                f.p.join(h.p, p),
                op,
                "constructor-bind",
                Value("self", h.data),
                f,
            )
            yield Value("object", a, a.p)
            return
        if h and h.kind in ("function", "method"):
            frames.append(self.invoke(f, op, h))
        elif not h:
            src = self.defined(u, op.func_var)
            if isinstance(src, ir.IRLoadAttr):
                for obj in self.read(f, src.base_var, src.stmt_id, d - 1):
                    if obj.kind != "object":
                        continue
                    owner = obj.data.owner
                    fn = self.method(owner, src.attr_name)
                    if not fn:
                        continue
                    p = f.p.join(obj.p).at(
                        src, "receiver-read", owner + "." + src.attr_name, "receiver-identity"
                    )
                    frames.append(
                        self.complete(
                            fn, self.arguments(f, op), p, op, "receiver-bind", Value("self", owner), f
                        )
                    )
        for cur in frames:
            for ret in self.returns.get(cur.u.scope_id, ()):
                for x in self.read(cur, ret.value_var, ret.stmt_id, d - 1):
                    p = x.p.join(cur.p).at(ret, "return", cur.u.qualname, "control-flow")
                    yield x._replace(p=p.at(op, "result", cur.u.qualname))


class Load(Read):
    """Authenticate the loader protocol and one reachable qualified symbol."""

    def qualified(self, text):
        if type(text) is not str or len(text) > 300 or not QUALIFIED.fullmatch(text):
            return None
        q = text.replace(":", ".")
        mod, _, name = q.rpartition(".")
        if name.startswith("__"):
            return None
        home = self.names.get(mod)
        u = self.native(q)
        if not home or home.kind is not ir.ScopeKind.MODULE or not u or self.parent_unit(u) is not home:
            return None
        if u.kind not in (ir.ScopeKind.FUNCTION, ir.ScopeKind.CLASS):
            return None
        return u

    def protocol(self, op, h):
        if any(star for _, star in op.pos_args) or any(k is None for k, _ in op.kw_args):
            self.reject("loader_spread")
        args = tuple(x for x, _ in op.pos_args)
        named = dict(op.kw_args)
        if len(named) != len(op.kw_args):
            self.reject("duplicate_loader_argument")
        aliases = None
        if h == ENTRY_NEW:
            if not args and set(named) == {"name", "value", "group"}:
                return named["value"], None, None
            if len(args) == 3 and not named:
                return args[1], None, None
            self.reject("loader_protocol")
        if not args:
            label = {
                MODULE_LOADER: "name",
                "pkgutil.resolve_name": "name",
                "pydoc.locate": "path",
                BY_NAME: "name",
            }.get(h)
            if not label or label not in named:
                self.reject("loader_protocol")
            args = (named.pop(label),)
        if h == BY_NAME:
            if len(args) > 2 or set(named) - {"aliases", "imp"} or len(args) == 2 and "aliases" in named:
                self.reject("loader_protocol")
            aliases = args[1] if len(args) == 2 else named.get("aliases")
        elif h == MODULE_LOADER:
            if len(args) > 2 or len(args) + len(named) > 2 or set(named) - {"package"}:
                self.reject("loader_protocol")
        elif named or len(args) != 1:
            self.reject("loader_protocol")
        return args[0], aliases, named.get("imp")

    def root(self, f, op, h, x, p):
        if x.kind not in ("literal", "entry") or type(x.data) is not str:
            return
        name = x.data
        p = x.p.join(p)
        if h == MODULE_LOADER:
            home = self.names.get(name)
            if (
                not MODULE.fullmatch(name)
                or not self.public(home)
                or home.kind is not ir.ScopeKind.MODULE
            ):
                self.stats["foreign_module"] += 1
                return
            yield Marker(home.qualname, p.at(op, "module-loader", name, "module-resolution"), "module")
            return
        if h == ENTRY_PARSE and x.kind != "entry":
            raw = name.partition("=")
            if not re.fullmatch(r"[a-zA-Z_][\w.-]*", raw[0].strip()) or not raw[1]:
                return
            name = raw[2].strip()
        elif h != ENTRY_PARSE and x.kind != "literal":
            return
        if ":" in name and h in (
            "pydoc.locate",
            "django.utils.module_loading.import_string",
            "scrapy.utils.misc.load_object",
        ):
            self.stats["unsupported_spelling"] += 1
            return
        u = self.qualified(name)
        if not u:
            self.stats["foreign_symbol"] += 1
            return
        if h in EXTERNAL or h == ENTRY_PARSE:
            p = p.join(gaps=("external-loader",))
        p = p.at(
            op, "resolve-string", ("colon=" if ":" in name else "dotted=") + name, "module-resolution"
        )
        p = p.at(self.defs[u.scope_id], "resolved-definition", u.qualname)
        if h in (ENTRY_PARSE, ENTRY_NEW):
            yield Marker(u.qualname, p, "entry", h)
        else:
            yield Marker(u.qualname, p)

    def comprehension(self, f, op, raw):
        u = f.u
        if u.qualname not in self.lens.defs:
            return None
        call = self.call(u, op)
        if not call:
            return None
        for n in ast.walk(self.lens.defs[u.qualname].node):
            if not isinstance(n, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                continue
            if not any(node is call for node in ast.walk(n)):
                continue
            if not isinstance(n, ast.ListComp) or len(n.generators) != 1:
                return ()
            g = n.generators[0]
            if g.ifs or g.is_async or not isinstance(g.target, ast.Name) or g.target.id != raw:
                return ()
            if not isinstance(n.elt, ast.Call) or not (n.elt is call or n.elt.func is call):
                return ()
            outer = unique(
                [
                    s
                    for s in u.stmts
                    if isinstance(s, ir.IRCallStmt)
                    and _span(s) == _span(n)
                    and s.func_var == "$opaque_ListComp"
                    and len(s.pos_args) == 2
                    and not s.kw_args
                ]
            )
            if not outer:
                return ()
            init = self.defined(u, outer.pos_args[0][0])
            item = self.defined(u, outer.pos_args[1][0])
            if not init or not item or _span(init) != _span(g.iter) or _span(item) != _span(n.elt):
                return ()
            if n.elt is not call and (not isinstance(item, ir.IRCallStmt) or item.func_var != op.target):
                return ()
            result = []
            for seq in self.read(f, outer.pos_args[0][0], op.stmt_id, self.limits.depth):
                if seq.kind != "sequence":
                    continue
                if len(seq.data) > self.limits.branches:
                    self.stats["width_limit"] += 1
                for i, v in enumerate(seq.data[: self.limits.branches]):
                    for element in self.material(v, self.limits.depth):
                        result.append(element.via(seq.p.at(outer, "comprehension-item", i, "iteration")))
            return tuple(result)
        return None

    def importer(self, f, op, name, p):
        custom = self.lexical(f.u, name, op.stmt_id)
        if not custom or custom.kind != "function":
            self.reject("importer_unknown")
        fn = self.native(custom.data)
        payload = Value("module-name")
        check = self.complete(fn, Packet((payload,)), p.join(custom.p), op, "importer-shape")
        ret = unique(self.returns.get(fn.scope_id, ()))
        if not ret:
            self.reject("importer_return")
        target = self.defined(fn, ret.value_var)
        if isinstance(target, ir.IRCopyVar):
            target = self.defined(fn, target.source)
        if not isinstance(target, ir.IRCallStmt) or target.stmt_id not in self.callsite:
            self.reject("importer_return")
        raw, _, _ = self.protocol(target, MODULE_LOADER)
        if self.written(fn, raw, target.stmt_id) or check.values.get(raw) is not payload:
            self.reject("importer_operand")
        h = self.direct.get(target.stmt_id)
        q = check.p
        if not h:
            attr = target.func_var
            value = check.values.get(attr)
            defs = self.written(fn, attr, target.stmt_id)
            if not value or len(defs) != 1 or not isinstance(defs[0], ir.IRCopyVar):
                self.reject("importer_alias")
            default = unique(self.material(value, self.limits.depth))
            if not default or default.kind != "literal":
                self.reject("importer_default")
            gates = [
                (test, jump)
                for test, jump in self.conditions(fn)
                if test.lineno <= _span(defs[0])[0] <= test.end_lineno
            ]
            if len(gates) != 1 or test_bool(gates[0][0].test, attr, default.data) is not True:
                self.reject("importer_condition")
            q = q.join(default.p).at(gates[0][1], "importer-default", attr).at(defs[0], "alias", attr)
            h = self.lexical(fn, defs[0].source, defs[0].stmt_id)
        if not h or h.kind != "import" or h.data != MODULE_LOADER:
            self.reject("importer_protocol")
        return (
            q.join(h.p)
            .at(target, "importer-call", h.data, "external-importer")
            .at(ret, "importer-return", fn.qualname)
        )

    def dispatch(self, f, pivot):
        op = pivot.op
        h = pivot.handler.data
        raw, aliases, importer = self.protocol(op, h)
        p = f.p.join(pivot.handler.p).at(op, "loader", h, "positive-path")
        if importer:
            p = self.importer(f, op, importer, p)
        args = self.comprehension(f, op, raw)
        if args is None:
            args = self.read(f, raw, op.stmt_id, self.limits.depth)
        if not args:
            self.reject("no_argument_source")
        tables = (
            ()
            if not aliases
            else tuple(
                t for t in self.read(f, aliases, op.stmt_id, self.limits.depth) if t.kind == "table"
            )
        )
        if aliases and not tables:
            self.reject("unresolved_registry")
        for x in args:
            if aliases:
                for table in tables:
                    for v in self.select(table, x, op, self.limits.depth):
                        yield from self.root(f, op, h, v, p)
                    if x.kind == "literal" and type(x.data) is str and x.data not in table.data:
                        yield from self.root(
                            f, op, h, x, p.join(table.p).at(op, "registry-miss", x.data)
                        )
            else:
                yield from self.root(f, op, h, x, p)

    def module_member(self, marker, st, name):
        if type(name) is not str or not name.isidentifier():
            return None
        q = norm(marker.q) + "." + name
        u = self.qualified(q)
        if not u:
            self.stats["foreign_symbol"] += 1
            return None
        p = marker.p.at(st, "module-member", q).at(
            self.defs[u.scope_id], "resolved-definition", u.qualname
        )
        return Marker(u.qualname, p)

    def entry_resolve(self, f, op, m):
        h, attr = m.index
        if op.kw_args:
            return None
        if attr == "resolve":
            if h != ENTRY_PARSE or op.pos_args:
                return None
        elif attr == "load":
            if op.pos_args:
                if h != ENTRY_PARSE or len(op.pos_args) != 1 or op.pos_args[0][1]:
                    return None
                arg = self.defined(f.u, op.pos_args[0][0])
                if not isinstance(arg, ir.IRAssignConst) or type(arg.lit_val) is not bool:
                    return None
        else:
            return None
        return Marker(m.q, m.p.at(op, "entry-resolve", attr, "resolution-protocol"))


class Flow(Load):
    """Propagate a selected value through real uses and the same caller stack."""

    def onward(self, f, raw, birth, m, d=0):
        if not raw:
            return
        if d > self.limits.hops:
            self.stats["hop_limit"] += 1
            return
        if self.stats["explored"] >= self.limits.work:
            self.stats["work_limit"] += 1
            return
        self.stats["explored"] += 1
        u = f.u
        seen = set()
        for op in self.uses.get((u.scope_id, raw), ()):
            if op.stmt_id in seen:
                continue
            seen.add(op.stmt_id)
            if birth and self.pos[op.stmt_id] <= self.pos[birth.stmt_id]:
                continue
            sources = self.written(u, raw, op.stmt_id)
            if (sources[-1] if sources else None) is not birth:
                self.stats["overwritten"] += 1
                continue
            try:
                self.transfer(f, raw, op, m, d + 1)
            except Refusal:
                continue

    def transfer(self, f, raw, op, m, d):
        u = f.u
        sid = op.stmt_id
        if isinstance(op, ir.IRCopyVar) and op.source == raw:
            self.onward(f, op.target, op, m._replace(p=m.p.at(op, "copy", op.target)), d)
        elif isinstance(op, ir.IRReturnStmt):
            if f.parent and f.call and f.call.target and op.value_var == raw:
                p = m.p.at(op, "selected-return", u.qualname, "control-flow").at(
                    f.call, "selected-result", u.qualname
                )
                self.onward(f.parent, f.call.target, f.call, m._replace(p=p), d)
            else:
                self.stats["no_return_consumer"] += 1
        elif isinstance(op, ir.IRLoadAttr) and op.base_var == raw:
            if m.kind == "module":
                x = self.module_member(m, op, op.attr_name)
                if x:
                    self.onward(f, op.target, op, x, d)
            elif m.kind == "entry" and op.attr_name in ("resolve", "load"):
                p = m.p.at(op, "entry-member", op.attr_name)
                self.onward(f, op.target, op, Marker(m.q, p, "entry-method", (m.index, op.attr_name)), d)
        elif isinstance(op, ir.IRStoreAttr) and op.value_var == raw and m.kind == "symbol":
            self.store(f, op, m, d)
        elif isinstance(op, ir.IRAllocObj) and op.alloc_kind == "tuple" and m.kind == "symbol":
            for i, x in enumerate(op.elem_vars):
                if x == raw:
                    packed = Marker(
                        m.q, m.p.at(op, "pack-selection", i), "tuple", (i, len(op.elem_vars))
                    )
                    self.onward(f, op.target, op, packed, d)
        elif isinstance(op, ir.IRLoadSubscr) and op.base_var == raw and m.kind == "keyword":
            self.no_known_mutation(u, raw)
            idx = self.defined(u, op.index_var)
            if literal_text(idx) == m.index:
                self.onward(f, op.target, op, Marker(m.q, m.p.at(op, "keyword-selection", m.index)), d)
        elif isinstance(op, ir.IRLoadSubscr) and op.base_var == raw and m.kind == "tuple":
            idx = self.defined(u, op.index_var)
            if (
                isinstance(idx, ir.IRAssignConst)
                and type(idx.lit_val) is int
                and idx.lit_val == m.index[0]
            ):
                self.onward(
                    f, op.target, op, Marker(m.q, m.p.at(op, "unpack-selection", idx.lit_val)), d
                )
        elif isinstance(op, ir.IRCallStmt):
            if op.func_var == "$opaque_unpack" and m.kind == "tuple":
                if op.pos_args != ((raw, False),) or op.kw_args:
                    return
                users = self.uses[u.scope_id, op.target]
                if len(users) != m.index[1] or not all(isinstance(x, ir.IRLoadSubscr) for x in users):
                    return
                indices = [self.defined(u, x.index_var) for x in users]
                if not all(isinstance(t, ir.IRAssignConst) and type(t.lit_val) is int for t in indices):
                    return
                if sorted(t.lit_val for t in indices) != list(range(m.index[1])):
                    return
                self.onward(f, op.target, op, m._replace(p=m.p.at(op, "unpack-tuple", m.index[1])), d)
                return
            if sid not in self.callsite:
                self.stats["non_physical_call"] += 1
                return
            if op.func_var == raw:
                if m.kind == "entry-method":
                    selected = self.entry_resolve(f, op, m)
                    if selected:
                        self.onward(f, op.target, op, selected, d)
                elif m.kind == "symbol":
                    self.offer(f, op, m)
                return
            h = self.direct.get(sid)
            if not h:
                self.stats["unresolved_consumer"] += 1
                return
            if h.kind == "builtin" and h.data == "getattr" and m.kind == "module":
                if (
                    op.kw_args
                    or len(op.pos_args) != 2
                    or any(star for _, star in op.pos_args)
                    or op.pos_args[0][0] != raw
                ):
                    return
                for x in self.read(f, op.pos_args[1][0], sid, self.limits.depth):
                    if x.kind != "literal":
                        continue
                    selected = self.module_member(m._replace(p=m.p.join(x.p)), op, x.data)
                    if selected:
                        self.onward(f, op.target, op, selected, d)
            elif h.kind in ("function", "method", "class"):
                v = Value("selected", m)
                if h.kind == "class":
                    init, p = self.initializer(h.data)
                    args = self.arguments(f, op, {raw: v})
                    next_frame = self.complete(
                        init, args, f.p.join(h.p, p), op, "constructor-bind", Value("self", h.data), f
                    )
                else:
                    next_frame = self.invoke(f, op, h, override={raw: v})
                for name, val in next_frame.values.items():
                    p = m.p.join(next_frame.p).at(op, "selected-parameter", name)
                    if val is v:
                        self.onward(next_frame, name, None, m._replace(p=p), d)
                    elif m.kind == "symbol" and val.kind == "tuple":
                        for i, item in enumerate(val.data):
                            if item is v:
                                self.onward(
                                    next_frame,
                                    name,
                                    None,
                                    Marker(
                                        m.q, p.at(op, "pack-selection", i), "tuple", (i, len(val.data))
                                    ),
                                    d,
                                )
                    elif m.kind == "symbol" and val.kind == "map":
                        for label, item in val.data:
                            if item is v:
                                self.onward(
                                    next_frame,
                                    name,
                                    None,
                                    Marker(m.q, p.at(op, "pack-key", label), "keyword", label),
                                    d,
                                )
        else:
            self.stats["unsupported_transfer"] += 1

    def store(self, f, st, m, d):
        u = f.u
        if not f.owner or st.base_var != first(u) or self.written(u, st.base_var, st.stmt_id):
            return
        cls = f.owner
        name = st.attr_name
        p = m.p.at(st, "selected-store", cls + "." + name, "mutable-field")
        self.stats["selected_stores"] += 1
        if self.selfstores.get((self.owner(u), name)) != [(u, st)]:
            self.reject("multiple_callback_stores")
        if f.call and f.parent and f.call.target and key(u.qualname) == "__init__":
            obj = f.call.target
            parent = f.parent
            if self.defined(parent.u, obj) is f.call:
                for read in self.uses.get((parent.u.scope_id, obj), ()):
                    if (
                        isinstance(read, ir.IRLoadAttr)
                        and read.base_var == obj
                        and read.attr_name == name
                        and self.pos[read.stmt_id] > self.pos[f.call.stmt_id]
                    ):
                        writes = self.attrs.get(name, ())
                        if any(
                            host is parent.u
                            and prior.base_var == obj
                            and self.pos[prior.stmt_id] < self.pos[read.stmt_id]
                            for host, prior in writes
                        ):
                            continue
                        q = p.at(read, "selected-read", name, "receiver-identity")
                        self.onward(parent, read.target, read, Marker(m.q, q), d)

        for host, read in self.atoms.get(name, ()):
            if self.owner(host) == cls and read.base_var == first(host):
                if host is u:
                    if self.pos[read.stmt_id] < self.pos[st.stmt_id]:
                        continue
                    at = f
                elif key(u.qualname) == "__init__":
                    try:
                        at = self.template(host, owner=cls)
                    except Refusal:
                        continue
                else:
                    continue
                q = p.join(at.p).at(read, "selected-read", name, "receiver-identity")
                self.onward(at, read.target, read, Marker(m.q, q), d)
            elif key(u.qualname) == "__init__" and f.call:
                self.remote(f, st, m._replace(p=p), host, read, d)

    def request_packets(self, op, m, target, args, receiver, p):
        """Rerun one entire activation with a common completion, never edit an inner call."""
        shape = target.param_sig
        default = dict(shape.default_init_vars)
        current = sum(len(v.data) if v.kind == "spread" else 1 for v in args.pos) + int(bool(receiver))
        actual = {k for k, _ in args.kw if k is not None}
        actual.update(k for key, v in args.kw if key is None for k, _ in v.data)
        names = (*shape.posonly_params, *shape.pos_or_kw_params)
        width = min(self.limits.branches, len(names) - current) if "open-positional" in p.gaps else 0
        for n in range(max(0, width) + 1):
            missing = tuple(
                k
                for k in (*names[current + n :], *shape.kwonly_params)
                if k not in actual and k not in default
            )
            if any(k in shape.posonly_params for k in missing):
                continue
            if not n and not missing or missing and "open-keywords" not in p.gaps:
                continue
            self._requests.add((op.stmt_id, m.q, n, missing))

    def retry_packets(self, entry, pivot):
        if not self._requests:
            return
        path = []
        root = entry
        while root.parent:
            path.append(root.call)
            root = root.parent
        if not root.u.param_sig:
            return
        for i, (site, name, n, keys) in enumerate(sorted(self._requests)):
            if i >= self.limits.branches:
                self.stats["packet_limit"] += 1
                break
            self.retry = site, name
            self.stats["packet_trials"] += 1
            try:
                active = self.template(root.u, packet=(n, keys))
                for call in reversed(path):
                    active = self.invoke(active, call, self.direct[call.stmt_id])
                for m in self.dispatch(active, pivot):
                    if m.q == name:
                        self.onward(active, pivot.op.target, pivot.op, m)
            except Refusal:
                pass
            finally:
                self.retry = None

    def offer(self, f, op, m):
        self.stats["considered"] += 1
        u = self.native(m.q)
        if not u:
            return
        receiver = None
        p = m.p
        if u.kind is ir.ScopeKind.CLASS:
            target, ctor = self.initializer(m.q)
            p = p.join(ctor)
            receiver = Value("self", m.q)
        else:
            target = u
        args = self.arguments(f, op)
        if self.retry is not None and self.retry != (op.stmt_id, m.q):
            return
        try:
            plan = self.complete(target, args, p, op, "bind", receiver, f)
        except Refusal as e:
            if (
                str(e) == "rejected_arity"
                and self.retry is None
                and "existential-arguments" in p.join(args.p).gaps
            ):
                self.request_packets(op, m, target, args, receiver, p.join(args.p))
            raise
        self.stats["candidate_paths"] += 1
        self.record(f, op, target, plan.p)


@dataclass(eq=False, slots=True)
class Carrier:
    owner: str
    parts: tuple
    fields: dict
    p: Proof


class Carriers(Flow):
    """Join a stored callback to a nested read through explicit object transport.

    An intervening field must receive the preceding instance, passed as a
    particular actual into a constructor or a bound method. An element used
    as a method receiver must itself come from a linked construction.
    """

    def overrides(self, f, me, op):
        out = {}
        for raw in (
            *[r for r, star in op.pos_args if not star],
            *[r for k, r in op.kw_args if k is not None],
        ):
            if self.written(f.u, raw, op.stmt_id):
                continue
            if raw == first(f.u) and me:
                out[raw] = Value("carrier", me)
            elif raw in f.values:
                out[raw] = f.values[raw]
        return out

    def slot_value(self, f, raw, sid):
        if raw in f.values and not self.written(f.u, raw, sid):
            return f.values[raw]
        return self.value_at(f, raw, sid)

    def form(self, init, local=None):
        owner = init.owner
        parts = [init]
        p = init.p
        fields = {}
        collided = set()

        def add(st, f):
            name = st.attr_name
            if name in fields:
                collided.add(name)
            fields[name] = (self.slot_value(f, st.value_var, st.stmt_id), st)

        for f in parts:
            if len(parts) > self.limits.carriers + 1:
                self.reject("delegation_limit")
            for st in f.u.stmts:
                if isinstance(st, ir.IRStoreAttr) and st.base_var == first(f.u):
                    if self.written(f.u, st.base_var, st.stmt_id):
                        self.reject("receiver_reassigned")
                    add(st, f)
                elif isinstance(st, ir.IRCallStmt):
                    h = self.direct.get(st.stmt_id)
                    if not h or h.kind != "unbound" or key(h.data) != "__init__":
                        continue
                    if not st.pos_args or st.pos_args[0] != (first(f.u), False):
                        self.reject("unbound_receiver")
                    fn = self.native(h.data)
                    if (
                        not fn
                        or self.owner(fn) not in self.w.order(owner)[1:]
                        or any(part.u is fn for part in parts)
                    ):
                        self.reject("foreign_base")
                    packet = self.arguments(f, st, self.overrides(f, None, st))
                    active = self.complete(fn, packet, p.join(h.p), st, "carrier-bind", None, f)
                    parts.append(replace(active, owner=owner))
                    p = active.p
        if local:
            f, op = local
            if self.defined(f.u, op.target) is not op:
                self.reject("ambiguous_carrier")
            for st in self.uses.get((f.u.scope_id, op.target), ()):
                if (
                    isinstance(st, ir.IRStoreAttr)
                    and st.base_var == op.target
                    and self.pos[st.stmt_id] > self.pos[op.stmt_id]
                ):
                    add(st, f)
        for name in tuple(fields):
            _, write = fields[name]
            for cls in self.w.order(owner):
                if any(z is not write for _, z in self.selfstores.get((cls, name), ())):
                    collided.add(name)
                if self.w.member(cls, name) or self.w.descriptor(cls, name):
                    collided.add(name)
        for name in collided:
            fields.pop(name, None)
        return Carrier(owner, tuple(parts), fields, p)

    def made(self, f, me, op, h, p):
        cls = h.data
        init, start = self.initializer(cls)
        args = self.arguments(f, op, self.overrides(f, me, op))
        trial = self.complete(
            init, args, p.join(f.p, h.p, start), op, "carrier-constructor", Value("self", cls), f
        )
        return self.form(trial, (f, op))

    def elements(self, value, p, depth=0):
        if depth > self.limits.callers:
            self.reject("item_depth_limit")
        if value.kind != "ref":
            return
        f, raw, before = value.data
        writes = self.written(f.u, raw, before)
        if not writes:
            return
        src = writes[-1]
        if isinstance(src, ir.IRCallStmt):
            h = self.direct.get(src.stmt_id)
            if not h or h.kind not in ("function", "method"):
                return
            child = self.invoke(f, src, h)
            for ret in self.returns.get(child.u.scope_id, ()):
                q = p.join(child.p).at(ret, "carrier-list-return", child.u.qualname)
                yield from self.elements(self.value_at(child, ret.value_var, ret.stmt_id), q, depth + 1)
            return
        if (
            not isinstance(src, ir.IRAllocObj)
            or src.alloc_kind != "list"
            or src.elem_vars
            or self.defined(f.u, raw) is not src
        ):
            return
        pairs = []
        for use in self.uses.get((f.u.scope_id, raw), ()):
            if self.pos[use.stmt_id] >= self.pos[before]:
                continue
            if not isinstance(use, ir.IRLoadAttr):
                return
            append = unique(self.uses.get((f.u.scope_id, use.target), ()))
            if use.attr_name in ("sort", "reverse"):
                if (
                    not isinstance(append, ir.IRCallStmt)
                    or append.pos_args
                    or append.kw_args
                    or append.func_var != use.target
                ):
                    return
                p = p.at(append, "reorder-list", use.attr_name, "iteration")
                continue
            if use.attr_name != "append":
                return
            if (
                not isinstance(append, ir.IRCallStmt)
                or append.func_var != use.target
                or append.kw_args
                or len(append.pos_args) != 1
                or append.pos_args[0][1]
            ):
                return
            item = self.defined(f.u, append.pos_args[0][0])
            if not isinstance(item, ir.IRCallStmt) or self.pos[item.stmt_id] >= self.pos[append.stmt_id]:
                return
            pairs.append((append, item))
        for append, item in pairs:
            classes = self.read(f, item.func_var, item.stmt_id, self.limits.depth)
            for cls in classes:
                if cls.kind != "class":
                    continue
                q = p.at(src, "carrier-list", "list").at(
                    append, "carrier-element", cls.data, "iteration"
                )
                x = self.made(f, None, item, cls, q)
                yield x

    def source_value(self, f, me, raw, before, p, d=0):
        if d > self.limits.depth:
            self.reject("carrier_depth_limit")
        writes = self.written(f.u, raw, before)
        if not writes:
            if raw == first(f.u):
                yield Value("carrier", me, p)
            return
        if len(writes) != 1:
            return
        st = writes[0]
        if isinstance(st, ir.IRCopyVar):
            yield from self.source_value(f, me, st.source, st.stmt_id, p.at(st, "copy", raw), d + 1)
        elif isinstance(st, ir.IRLoadAttr):
            for obj in self.source_value(f, me, st.base_var, st.stmt_id, p, d + 1):
                if obj.kind != "carrier":
                    continue
                src = obj.data
                if st.attr_name not in src.fields:
                    continue
                field, write = src.fields[st.attr_name]
                if (
                    any(a.u is f.u for a in src.parts)
                    and self.w.layout[write.stmt_id][0] is f.u
                    and self.pos[write.stmt_id] >= self.pos[st.stmt_id]
                ):
                    continue
                q = (
                    obj.p.join(src.p)
                    .at(write, "carrier-write", src.owner + "." + st.attr_name)
                    .at(st, "carrier-read", st.attr_name)
                )
                yield field.via(q)
        elif isinstance(st, ir_ops.IRUnaryOp) and st.op.value == "iter_next":
            start = self.defined(f.u, st.operand_var)
            if not isinstance(start, ir_ops.IRUnaryOp) or start.op.value != "iter_init":
                return
            for collection in self.source_value(f, me, start.operand_var, start.stmt_id, p, d + 1):
                q = collection.p.at(start, "carrier-iterator", "iter").at(st, "carrier-next", "next")
                for item in self.elements(collection, q):
                    yield Value("carrier", item, item.p)

    def carrier_frames(self, me):
        yield from me.parts
        for cls in self.w.order(me.owner):
            for fn in self.all_methods.get(cls, ()):
                name = key(fn.qualname)
                if name == "__init__" or not first(fn) or self.method(me.owner, name) is not fn:
                    continue
                calls = self.in_scope_calls.get(fn.scope_id, ())
                if not any(
                    any(raw == first(fn) for raw, _ in op.pos_args)
                    or any(raw == first(fn) for _, raw in op.kw_args)
                    for op in calls
                ):
                    continue
                try:
                    yield self.template(fn, owner=me.owner)
                except Refusal:
                    continue

    def next_objects(self, me, p):
        for f in self.carrier_frames(me):
            for op in self.in_scope_calls.get(f.u.scope_id, ()):
                if self.written(f.u, first(f.u), op.stmt_id):
                    continue
                if not any(x == first(f.u) and not star for x, star in op.pos_args) and not any(
                    k and x == first(f.u) for k, x in op.kw_args
                ):
                    continue
                h = self.direct.get(op.stmt_id)
                if h and h.kind == "class":
                    try:
                        yield self.made(f, me, op, h, p)
                    except Refusal:
                        pass
                    continue
                if h:
                    continue
                src = self.defined(f.u, op.func_var)
                if not isinstance(src, ir.IRLoadAttr):
                    continue
                try:
                    for obj in self.source_value(f, me, src.base_var, src.stmt_id, p.join(f.p)):
                        if obj.kind != "carrier" or obj.data is me:
                            continue
                        receiver = obj.data
                        fn = self.method(receiver.owner, src.attr_name)
                        if not fn:
                            continue
                        q = obj.p.at(src, "carrier-member", fn.qualname, "receiver-identity")
                        packet = self.arguments(f, op, self.overrides(f, me, op))
                        child = self.complete(
                            fn, packet, q, op, "carrier-bind", Value("self", receiver.owner), f
                        )
                        for alloc in self.in_scope_calls.get(fn.scope_id, ()):
                            target = self.direct.get(alloc.stmt_id)
                            if target and target.kind == "class":
                                try:
                                    yield self.made(child, receiver, alloc, target, child.p)
                                except Refusal:
                                    continue
                except Refusal:
                    continue

    def remote(self, f, st, m, host, read, d):
        self.stats["remote_read"] += 1
        if not self.owner(host) or self.method(self.owner(host), key(host.qualname)) is not host:
            return
        calls = self.uses.get((host.scope_id, read.target), ())
        if not any(isinstance(op, ir.IRCallStmt) and op.func_var == read.target for op in calls):
            return
        chain = []
        current = read
        while current.base_var != first(host):
            source = self.defined(host, current.base_var)
            if (
                not isinstance(source, ir.IRLoadAttr)
                or self.pos[source.stmt_id] >= self.pos[current.stmt_id]
            ):
                return
            chain.append(source)
            if len(chain) > self.limits.carriers:
                self.reject("carrier_limit")
            current = source
        if not chain or self.written(host, first(host), current.stmt_id):
            return
        init = self.form(f)
        if st.attr_name not in init.fields or init.fields[st.attr_name][1] is not st:
            return
        frontier = [(init, m.p)]
        for slot in chain:
            fresh = []
            for me, p in frontier:
                for obj in self.next_objects(me, p):
                    self.stats["carrier_trials"] += 1
                    if slot.attr_name not in obj.fields:
                        continue
                    source, write = obj.fields[slot.attr_name]
                    if source.kind != "carrier" or source.data is not me:
                        continue
                    label = obj.owner + "." + slot.attr_name
                    q = (
                        p.join(obj.p)
                        .at(write, "carrier-write", label)
                        .at(slot, "carrier-read", label, "object-activation", "mutable-field")
                    )
                    self.stats["carrier_links"] += 1
                    fresh.append((obj, q))
                    if len(fresh) >= self.limits.branches:
                        self.stats["width_limit"] += 1
                        break
            if not fresh:
                self.reject("disconnected_receiver")
            frontier = fresh
        for obj, p in frontier:
            if self.method(obj.owner, key(host.qualname)) is not host:
                continue
            active = self.template(host, owner=obj.owner)
            q = p.join(active.p).at(
                read, "selected-read", f.owner + "." + read.attr_name, "receiver-identity"
            )
            self.onward(active, read.target, read, Marker(m.q, q), d)


def checksum(w, path):
    """Commit to every normalized source step even if a long proof is shortened."""
    import hashlib
    import json
    from pythonstan.tcb_core.gates.indirection_v31.route_labels import stable

    rows = []
    for op, site, label in path:
        unit, stmt = w.layout[site]
        rows.append((op, norm(unit.qualname), type(stmt).__name__, _span(stmt), norm(label)))
    blob = json.dumps(
        list(stable(rows)), sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return hashlib.sha256(blob).hexdigest()


class Scanner(Carriers):
    def __init__(self, w, limits=DISCOVERY):
        self.w = w
        if (
            not 0 <= limits.level <= DISCOVERY.level
            or not 1 <= limits.path <= 64
            or any(
                type(getattr(limits, n)) is not int or getattr(limits, n) < int(n != "level")
                for n in limits.__dataclass_fields__
            )
        ):
            raise ValueError("invalid enumeration limits")
        self.limits = limits
        self.support = {}
        self.origins = defaultdict(set)
        self.full = {}
        self._rows = None
        self.roots = {}
        self.pivots = []
        self.count = self.stats = Counter()
        names = {norm(q) for q in w.keys}
        modules = {norm(q) for q in w.lens.modules}
        by_module = False
        for u in w.units.values():
            for st in u.stmts:
                if isinstance(st, ir.IRImportStmt) and st.module_qualname == "importlib":
                    by_module = True
                name = literal_text(st)
                if not name or len(name) > 300:
                    continue
                text = (
                    name.partition("=")[2].strip()
                    if re.fullmatch(r"[a-zA-Z_][\w.-]*\s*=\s*[^=]+", name)
                    else name
                )
                q = text.replace(":", ".")
                if q in names and QUALIFIED.fullmatch(text) or q in modules and MODULE.fullmatch(name):
                    self.roots[st.stmt_id] = (u.qualname, _span(st), name)
        if not by_module:
            self.roots = {
                site: info
                for site, info in self.roots.items()
                if info[2].replace(":", ".") not in modules
            }
        if self.roots:
            super().__init__(w, limits)
        self.stats["roots"] = len(self.roots)

    def shorten(self, steps):
        if len(steps) <= self.limits.path:
            return steps
        keep = {
            "literal",
            "constructor-bind",
            "entry-shape",
            "importer-shape",
            "helper-bind",
            "receiver-bind",
            "bind",
            "overlay-bind",
            "registry-copy",
            "registry-update",
            "select-key",
            "resolve-string",
            "module-loader",
            "module-member",
            "entry-resolve",
            "field-write",
            "field-read",
            "class-default",
            "selected-store",
            "selected-read",
            "selected-parameter",
            "carrier-read",
            "carrier-write",
            "carrier-bind",
            "carrier-constructor",
            "carrier-member",
            "carrier-element",
            "selected-return",
            "selected-result",
            "positional-witness",
            "keywords-witness",
            "forward-positional",
            "forward-keywords",
        }
        selected = tuple(x for x in steps if x.operation in keep)
        if len(selected) + 1 > self.limits.path:
            self.reject("path_limit")
        self.stats["shortened"] += 1
        return (*selected[:-1], Step("full-path", steps[0].site, checksum(self.w, steps)), selected[-1])

    def record(self, f, op, target, p):
        if not valid(f.u.qualname) or not valid(target.qualname):
            self.reject("foreign_endpoint")
        if not all(z.site in self.w.layout for z in p.path):
            self.reject("unknown_site")
        if not all(self.public(self.w.layout[z.site][0]) for z in p.path):
            self.reject("foreign_path")
        source = tuple(z.site for z in p.path if z.operation == "literal" and z.site in self.roots)
        if not source:
            self.reject("no_physical_root")
        ops = {z.operation for z in p.path}
        family = (
            "symbol.stored"
            if "selected-store" in ops
            else "symbol.registry"
            if "select-key" in ops
            else "symbol.module"
            if "module-member" in ops
            else "symbol.entry"
            if "entry-resolve" in ops
            else "symbol.direct"
        )
        steps = self.shorten(p.path)
        row = Candidate(
            f.u.qualname, target.qualname, _span(op), op.stmt_id, family, "structural", steps, p.gaps
        )
        self.full[row] = p.path
        self.support[row] = source
        self.origins[identity(row)].update(source)
        self.stats["tier_" + str(tier(row)) + "_support"] += 1

    def rank(self, r):
        return (
            tier(r),
            "existential-arguments" in r.gaps,
            len(r.gaps),
            len(self.full[r]),
            checksum(self.w, self.full[r]),
        )

    def scan(self, focus=None):
        if self._rows is None:
            self._generate()
        return tuple(r for r in self._rows if focus is None or r.statement in focus)

    def _generate(self):
        for pivot in self.pivots:
            self.stats["searched"] += 1
            for i, f in enumerate(self.activations(pivot.u)):
                if i >= self.limits.contexts:
                    self.stats["context_limit"] += 1
                    break
                self.stats["caller_bindings"] += 1
                selected = False
                self._requests = set()
                self.retry = None
                try:
                    for m in self.dispatch(f, pivot):
                        self.stats["resolved_inputs"] += 1
                        selected = True
                        self.onward(f, pivot.op.target, pivot.op, m)
                except Refusal:
                    pass
                if not selected:
                    self.stats["unresolved_inputs"] += 1
                self.retry_packets(f, pivot)
        result = {}
        for row in sorted(self.support, key=self.rank):
            if tier(row) > self.limits.level:
                continue
            result.setdefault(identity(row), row)
        self._rows = tuple(result[k] for k in sorted(result))
        self.stats["supported_roots"] = len({site for roots in self.support.values() for site in roots})
        for r in self._rows:
            self.stats["enumerated"] += 1
            self.stats["tier_" + str(tier(r)) + "_directions"] += 1
            self.stats["existential" if "existential-arguments" in r.gaps else "fully_shaped"] += 1
