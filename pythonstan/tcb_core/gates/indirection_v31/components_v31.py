"""Conditional collection-to-method sketches on a single signed World.

This bounded source interpreter carries one declared member at a time. It
never instantiates user objects, executes imports or writes to solver state.
All values, including initializer results, remain local hypotheses. A native
binding proves only feasibility of the chosen argument shape. See scan().
"""

from __future__ import annotations

import ast
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from pythonstan.frontend.semantic_index_v31 import members, production
from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates.indirection_v31.branch_state import BranchValue, fork
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.indirection_v31.p03_dynamic import _LOADERS, _STANDARD
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import norm
from pythonstan.tcb_core.gates.witness_family_v31 import _public
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
    CallBindingError,
    CallBindProcessor,
    KeywordExpansion,
    StarredArgument,
)

CHANNEL = "components"


@dataclass(frozen=True, slots=True)
class Limits:
    depth: int = 16
    path: int = 64
    arity: int = 96
    roots: int = 512
    starts: int = 128
    operations: int = 12000
    contexts: int = 192
    items: int = 64
    shapes: int = 12
    delegates: int = 0

    def __post_init__(self):
        if not all(
            type(getattr(self, k)) is int and getattr(self, k) > 0
            for k in self.__dataclass_fields__
            if k != "delegates"
        ):
            raise ValueError("limits must be positive integers")
        if type(self.delegates) is not int or not 0 <= self.delegates <= 2:
            raise ValueError("delegates must be 0, 1 or 2")
        if self.path > 64:
            raise ValueError("native route limit is 64")


DISCOVERY = Limits(delegates=2)


class Stop(Exception):
    """A bounded analysis trial ended without supplying further support."""


@dataclass(frozen=True, slots=True)
class Proof:
    path: tuple = ()
    gaps: tuple = ()

    def via(self, *extra, gap=None):
        steps = list(self.path)
        gaps = set(self.gaps)
        for x in extra:
            if x is None:
                continue
            if isinstance(x, Step):
                steps.append(x)
            else:
                other = x if isinstance(x, Proof) else x.proof
                steps.extend(other.path)
                gaps.update(other.gaps)
        if gap:
            gaps.add(gap)
        return Proof(tuple(dict.fromkeys(steps)), tuple(sorted(gaps)))

    def at(self, site, op, name, gap=None):
        return self.via(Step(op, site.stmt_id, str(name)), gap=gap)


@dataclass(eq=False, slots=True)
class Obj(BranchValue):
    cls: str
    fields: dict = field(default_factory=dict)

    def fork(self, visit):
        return replace(self, fields=visit(self.fields))


@dataclass(eq=False, slots=True)
class Mapping(BranchValue):
    entries: list = field(default_factory=list)
    usable: bool = True
    forwarded: bool = False

    def fork(self, visit):
        return replace(self, entries=visit(self.entries))


@dataclass(eq=False, frozen=True, slots=True)
class V(BranchValue):
    kind: str = "unknown"
    data: object = None
    proof: Proof = Proof()

    def fork(self, visit):
        return replace(self, data=visit(self.data))

    def with_(self, *links, gap=None):
        return replace(self, proof=self.proof.via(*links, gap=gap))

    def at(self, site, op, name, gap=None):
        return replace(self, proof=self.proof.at(site, op, name, gap))


UNKNOWN = V()
NONE = V("literal", None)


@dataclass(slots=True)
class Frame:
    unit: object
    mode: str
    env: dict
    proof: Proof
    depth: int

    def get(self, k):
        return self.env.get(k, UNKNOWN)


class Root(NamedTuple):
    owner: str
    field: str
    cls: str
    literal: str
    proof: Proof


class Install(NamedTuple):
    host: str
    name: str
    entry: str
    statement: int


class Arguments(NamedTuple):
    pos: tuple
    kw: tuple
    proof: Proof = Proof()


def _bound_names(sig):
    return (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params)


def _same_key(left, right):
    """Literal and symbolic keys use equality, simulated objects use identity."""
    if left.kind != right.kind:
        return False
    if left.data is right.data:
        return True
    return left.kind in ("class", "literal", "reference") and left.data == right.data


def _live(v, depth=0):
    if v.kind in ("class", "item", "reference", "graph", "bound-component"):
        return True
    if depth >= 6:
        return False
    if v.kind in ("tuple", "list", "sequence"):
        return any(_live(x, depth + 1) for x in v.data)
    if v.kind == "dict":
        return any(_live(k, depth + 1) or _live(x, depth + 1) for k, x in v.data.entries)
    return False


def _truth(v):
    if v.kind == "literal":
        return bool(v.data)
    if v.kind in ("class", "reference", "bound-component"):
        return True
    if v.kind in ("tuple", "list", "sequence"):
        return True if v.data else None
    return None


def _immutable_default(n):
    if isinstance(n, ast.Constant) and type(n.value) in (bool, str, int, type(None)):
        return V("literal", n.value)
    if isinstance(n, ast.Tuple) and not any(isinstance(x, ast.Starred) for x in n.elts):
        return V("tuple", tuple(_immutable_default(x) for x in n.elts))
    return UNKNOWN


class Index:
    """All matches are physical, unambiguous and limited to this World."""

    def __init__(self, w, lim, count):
        self.w = w
        self.lim = lim
        self.count = count
        self.binder = CallBindProcessor()
        self.units = {}
        self.mods = {}
        self.definition = {}
        self.stmts = {}
        self.nodes = {}
        self.fields = defaultdict(list)
        self.rebindings = {}
        self.method_sets = {}
        self.wild = set()
        self.declared = {}
        self.names = Counter(norm(u.qualname) for u in w.units.values())
        for u in w.units.values():
            if not _public(norm(u.module_qualname)) or u.module_qualname in w.tainted:
                continue
            if u.kind is ir.ScopeKind.MODULE:
                self.mods[u.module_qualname] = u
                if any(isinstance(t, ir.IRImportStmt) and t.imported_symbol == "*" for t in u.stmts):
                    self.wild.add(u.module_qualname)
            if self.names[norm(u.qualname)] == 1 and u.qualname not in w.lens.ambiguous:
                self.units[u.qualname] = u
            for t in u.stmts:
                if isinstance(t, (ir.IRClassDef, ir.IRFuncDef)):
                    self.definition[t.child_scope_id] = (u, t)
        self.classes = {q: v for q, v in w.classes.items() if q in self.units and q in w.definitions}
        self.functions = {
            q: self.units[q]
            for q in w.lens.defs
            if q in self.units and self.units[q].kind is ir.ScopeKind.FUNCTION
        }
        for q, unit in self.functions.items():
            fn = w.lens.defs[q]
            if fn.owner and first(unit):
                self.fields[fn.owner].append(q)
        self.count["classes"] = len(self.classes)
        self.count["functions"] = len(self.functions)

    def one(self, u, key):
        rows = self.w.binding.get((u.scope_id, key), ())
        return rows[0] if len(rows) == 1 else None

    def at(self, u, n, kind, *, raw=False, test=None):
        if u.scope_id not in self.stmts:
            by = defaultdict(list)
            for st in u.stmts:
                by[_span(st)].append(st)
            self.stmts[u.scope_id] = by
        rows = [
            s
            for s in self.stmts[u.scope_id].get(_span(n), ())
            if isinstance(s, kind)
            and (raw or s.stmt_id not in u.compiler_only_dispatch_ids)
            and (not test or test(s))
        ]
        if len(rows) != 1:
            return None
        st = rows[0]
        pair = self.w.layout.get(st.stmt_id)
        return st if pair and pair[0] is u and pair[1] is st else None

    def operand_name(self, u, raw, expected):
        if raw == expected:
            return True
        for _ in range(4):
            copy = self.one(u, raw)
            if not isinstance(copy, ir.IRCopyVar):
                return False
            raw = copy.source
            if raw == expected:
                return True
        return False

    def call(self, u, n):
        st = self.at(u, n, ir.IRCallStmt)
        if not st:
            return None
        if tuple(isinstance(arg, ast.Starred) for arg in n.args) != tuple(
            star for _, star in st.pos_args
        ):
            return None
        if tuple(k.arg for k in n.keywords) != tuple(k for k, _ in st.kw_args):
            return None
        if isinstance(n.func, ast.Name):
            if not self.operand_name(u, st.func_var, n.func.id):
                return None
        elif isinstance(n.func, ast.Attribute):
            load = self.one(u, st.func_var)
            if (
                not isinstance(load, ir.IRLoadAttr)
                or load.attr_name != n.func.attr
                or _span(load) != _span(n.func)
            ):
                return None
            if isinstance(n.func.value, ast.Name) and not self.operand_name(
                u, load.base_var, n.func.value.id
            ):
                return None
        elif isinstance(n.func, ast.Call):
            inner = self.at(u, n.func, ir.IRCallStmt)
            if not inner or not self.operand_name(u, st.func_var, inner.target):
                return None
        for syntax, raw in zip(n.args, st.pos_args, strict=True):
            arg = syntax.value if isinstance(syntax, ast.Starred) else syntax
            if isinstance(arg, ast.Name) and not self.operand_name(u, raw[0], arg.id):
                return None
        for syntax, raw in zip(n.keywords, st.kw_args, strict=True):
            if isinstance(syntax.value, ast.Name) and not self.operand_name(u, raw[1], syntax.value.id):
                return None
        return st

    def unique(self, q):
        if q not in self.classes:
            return False
        host, decl = self.w.definitions[q]
        return (
            host.module_qualname not in self.wild
            and self.one(host, decl.target_var) is decl
            and not decl.decorator_vars
            and self.classes[q].scope_id == decl.child_scope_id
        )

    def global_ref(self, u, node):
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name) or u.module_qualname in self.wild:
            return False
        if u.kind is not ir.ScopeKind.MODULE and root.id in (u.local_vars | u.free_vars):
            return False
        mod = self.mods.get(u.module_qualname)
        return mod is not None and (self.one(mod, root.id) is not None)

    def builtin(self, u, key):
        m = self.mods.get(u.module_qualname)
        return (
            m is not None
            and u.module_qualname not in self.wild
            and key not in u.local_vars | u.free_vars
            and not self.w.binding.get((m.scope_id, key))
        )

    def symbol(self, u, node, table):
        if not self.global_ref(u, node):
            return None
        return self.w.symbol(u.module_qualname, node, table)

    def member(self, c, k):
        m = self.w.member(c, k)
        if not m or m.binding != "method" or m.scope.qualname not in self.functions:
            return None
        fn = self.w.lens.defs[m.scope.qualname].node
        if fn.decorator_list or not isinstance(fn, ast.FunctionDef):
            return None
        if not self.definition.get(m.scope.scope_id):
            return None
        if self.w.keys[m.scope.qualname][0] is not m.scope:
            return None
        return m

    def methods(self, c):
        if c not in self.method_sets:
            self.method_sets[c] = tuple(self._methods(c))
        return self.method_sets[c]

    def _methods(self, c):
        used = set()
        for p in self.w.order(c):
            for q in self.fields.get(p, ()):
                k = q.rsplit(".", 1)[-1]
                if k not in used:
                    used.add(k)
                    m = self.member(c, k)
                    if m and m.scope.qualname == q:
                        yield m.scope

    def node(self, u):
        f = self.w.lens.defs.get(u.qualname)
        return f.node if f else self.nodes.get(u.scope_id)

    def _literal(self, text):
        root, sep, tail = text.partition(":")
        if not sep:
            root, _, tail = text.rpartition(".")
        bits = root.split(".") + tail.split(".")
        if not root or not tail or not all(p.isidentifier() and not p.startswith("__") for p in bits):
            return None
        q = self.w.name(".".join(bits))
        if not q or q not in self.classes or norm(self.classes[q].module_qualname) != root:
            return None
        return q

    def roots(self):
        total = 0
        for c, u in sorted(self.classes.items()):
            if not self.unique(c):
                continue
            for n in self.w.lens.classes[c].body:
                if (
                    not isinstance(n, ast.Assign)
                    or len(n.targets) != 1
                    or not isinstance(n.targets[0], ast.Name)
                ):
                    continue
                if not isinstance(n.value, (ast.List, ast.Tuple, ast.Set)):
                    continue
                key = n.targets[0].id
                coll = self.at(u, n.value, ir.IRAllocObj)
                if (
                    not coll
                    or self.one(u, key) is not coll
                    or coll.alloc_kind != type(n.value).__name__.lower()
                ):
                    continue
                if len(coll.elem_vars) != len(n.value.elts) or any(
                    isinstance(t, ast.Starred) for t in n.value.elts
                ):
                    continue
                self.count["collections"] += 1
                for elem, slot in zip(n.value.elts, coll.elem_vars, strict=True):
                    text = ""
                    if isinstance(elem, ast.Constant) and type(elem.value) is str:
                        st = self.one(u, slot)
                        if (
                            not isinstance(st, ir.IRAssignConst)
                            or st.lit_val != elem.value
                            or _span(st) != _span(elem)
                        ):
                            continue
                        text = elem.value
                        cls = self._literal(text)
                    else:
                        st = coll
                        if isinstance(elem, ast.Name) and not self.operand_name(u, slot, elem.id):
                            continue
                        cls = self.symbol(u, elem, self.classes)
                    if not cls or not self.unique(cls):
                        continue
                    total += 1
                    if total > self.lim.roots:
                        self.count["root_limit"] += 1
                        return
                    self.count["roots"] += 1
                    proof = Proof().at(self.w.definitions[cls][1], "class", cls)
                    if text:
                        proof = proof.at(st, "qualified-name", text)
                    proof = proof.at(coll, "collection", c + "." + key, "declaration-live")
                    yield Root(c, key, cls, text, proof)

    def installations(self, owner):
        """Find actual source writes of the collection manager to a host field."""
        if self.declared:
            return self.declared.get(owner, ())
        found = defaultdict(list)
        for fn, u in sorted(self.functions.items()):
            body = self.w.lens.defs[fn]
            host = body.owner
            recv = first(u)
            if not recv or host not in self.classes:
                continue
            if not any(isinstance(t, ir.IRStoreAttr) and t.base_var == recv for t in u.stmts):
                continue
            if not self.member(host, body.short) or self.w.binding.get((u.scope_id, recv)):
                continue
            for n in members(body.node):
                if (
                    not isinstance(n, ast.Assign)
                    or len(n.targets) != 1
                    or not isinstance(n.value, ast.Call)
                ):
                    continue
                dst = n.targets[0]
                if (
                    not isinstance(dst, ast.Attribute)
                    or not isinstance(dst.value, ast.Name)
                    or dst.value.id != recv
                ):
                    continue
                f = n.value.func
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == recv:
                    cls = host + "." + f.attr
                else:
                    cls = self.symbol(u, f, self.classes)
                if cls not in self.classes:
                    continue
                site = self.call(u, n.value)
                if not site or not site.target:
                    continue
                store = self.at(u, dst, ir.IRStoreAttr)
                if (
                    not store
                    or store.value_var != site.target
                    or store.base_var != recv
                    or store.attr_name != dst.attr
                ):
                    continue
                if self.replaced(host, dst.attr, store):
                    self.count["replaced_carrier"] += 1
                    continue
                if len(found[cls]) >= self.lim.starts:
                    self.count["start_limit"] += 1
                    continue
                found[cls].append(Install(host, dst.attr, fn, site.stmt_id))
        self.declared = {key: tuple(v) for key, v in found.items()}
        self.declared.setdefault(owner, ())
        return self.declared[owner]

    def starts(self, root):
        installs = self.installations(root.owner)
        if installs:
            yield from installs
            return
        # A collection can also be traversed by its declaring object. Require a
        # direct read and a physical loop in the same externally callable method.
        if self.replaced(root.owner, root.field, None):
            return
        found = 0
        for u in self.methods(root.owner):
            receiver = first(u)
            if not receiver or self.w.binding.get((u.scope_id, receiver)):
                continue
            if not any(
                isinstance(st, ir.IRLoadAttr) and st.base_var == receiver and st.attr_name == root.field
                for st in u.stmts
            ):
                continue
            if not any(isinstance(st, ir_ops.IRUnaryOp) and st.op.name == "ITER_NEXT" for st in u.stmts):
                continue
            found += 1
            if found > self.lim.starts:
                self.count["start_limit"] += 1
                break
            self.count["direct_entries"] += 1
            yield Install(root.owner, "", u.qualname, self.definition[u.scope_id][1].stmt_id)

    def replaced(self, cls, attr, allowed):
        if cls not in self.rebindings:
            by = defaultdict(list)
            for u in self.methods(cls):
                for s in u.stmts:
                    if isinstance(s, ir.IRStoreAttr) and s.base_var == first(u):
                        by[s.attr_name].append(s)
                    if (
                        isinstance(s, ir.IRCallStmt)
                        and s.func_var in ("setattr", "delattr")
                        and len(s.pos_args) >= 2
                        and s.pos_args[0] == (first(u), False)
                    ):
                        name = self.one(u, s.pos_args[1][0])
                        if isinstance(name, ir.IRAssignConst) and type(name.lit_val) is str:
                            by[name.lit_val].append(s)
            self.rebindings[cls] = by
        return any(s is not allowed for s in self.rebindings[cls].get(attr, ()))

    def extern(self, u, n):
        if not self.global_ref(u, n):
            return ""
        if not isinstance(n, ast.Name):
            return ""
        mod = self.mods[u.module_qualname]
        st = self.one(mod, n.id)
        if not isinstance(st, ir.IRImportStmt) or not st.imported_symbol:
            return ""
        name = self.w.lens.imports.get(u.module_qualname, {}).get(n.id, "")
        if name in self.w.keys or name.rpartition(".")[0] in self.mods:
            return ""
        return name if name in _STANDARD or name.rsplit(".", 1)[-1] in _LOADERS else ""


class Binding:
    """One concrete marker per operand. The resulting plan carries identity."""

    def default(self, u, key, raw):
        unit = self.index
        d = unit.definition.get(u.scope_id)
        n = unit.node(u)
        if not d or not n or not isinstance(n, ast.FunctionDef):
            return UNKNOWN
        parent, _ = d
        args = n.args
        names = [a.arg for a in (*args.posonlyargs, *args.args)]
        default = dict(zip(names[len(names) - len(args.defaults) :], args.defaults, strict=True))
        default.update((k.arg, v) for k, v in zip(args.kwonlyargs, args.kw_defaults, strict=True) if v)
        val = default.get(key)
        if not val:
            return UNKNOWN
        st = unit.one(parent, raw)
        if not st:
            return UNKNOWN
        out = _immutable_default(val)
        if out.kind == "tuple":
            if (
                not isinstance(st, ir.IRAllocObj)
                or st.alloc_kind != "tuple"
                or len(out.data) != len(st.elem_vars)
            ):
                return UNKNOWN
        elif out.kind == "literal":
            if (
                not isinstance(st, ir.IRAssignConst)
                or type(st.lit_val) != type(out.data)
                or st.lit_val != out.data
            ):
                return UNKNOWN
        else:
            return UNKNOWN
        return out.at(st, "default", key)

    def _pack_arguments(self, args, mark):
        flat = 0
        positional = []
        keys = []
        for v in args.pos:
            if v.kind == "star":
                flat += len(v.data)
                positional.append(StarredArgument(tuple(map(mark, v.data))))
            else:
                flat += 1
                positional.append(mark(v))
        for k, v in args.kw:
            if k is None:
                if (
                    v.kind != "dict"
                    or not v.data.usable
                    or any(
                        x.kind != "literal" or type(x.data) is not str for x, _ in v.data.entries
                    )
                ):
                    self.count["unresolved_arity"] += 1
                    return None
                flat += len(v.data.entries)
                keys.append(KeywordExpansion(tuple((x.data, mark(y)) for x, y in v.data.entries)))
            else:
                flat += 1
                keys.append((k, mark(v)))
        if flat > self.lim.arity:
            self.count["arity_limit"] += 1
            return None
        return CallArguments(tuple(positional), tuple(keys))

    def _record_failure(self, answer, args, proof):
        self.count["failed_binds"] += 1
        if not isinstance(answer, CallBindingError):
            self.count["unresolved_arity"] += 1
            return
        self.count["rejected_arity"] += 1
        self.count["binding_" + answer.kind.value] += 1
        if "existential-arguments" in args.proof.gaps or "existential-arguments" in proof.gaps:
            self.count["open_conflict_rejected"] += 1

    def bind(self, u, args, receiver, site, proof, *, entry=False):
        sig = u.param_sig
        if not sig:
            self.count["missing_signature"] += 1
            return None
        data = OperandLinks()
        mark = data.mark

        packet = self._pack_arguments(args, mark)
        if packet is None:
            return None
        defaults = {raw: mark(self.default(u, k, raw)) for k, raw in sig.default_init_vars}
        recv = mark(receiver) if receiver is not None else None
        self.count["native_binds"] += 1
        answer = self.index.binder.bind_call_arguments(sig, packet, defaults, bound_self=recv)
        if not isinstance(answer, BindingPlan):
            self._record_failure(answer, args, proof)
            return None
        self.count["native_success"] += 1
        p = proof.via(args.proof).at(site, "entry-shape" if entry else "bind", u.qualname)
        env = dict(data.named(answer.named))
        if answer.varargs:
            k, items = answer.varargs
            env[k] = V("tuple", data.positional(items), args.proof)
        if answer.kwargs:
            k, items = answer.kwargs
            entries = Mapping(
                [(V("literal", name), x) for name, x in data.named(items)], forwarded=True
            )
            env[k] = V("dict", entries, args.proof)
        return env, p

    def entry(self, u, receiver, packet, stage):
        sig = u.param_sig
        if not sig or not first(u) or u.scope_id not in self.index.definition:
            return None
        _, st = self.index.definition[u.scope_id]
        pos = (*sig.posonly_params, *sig.pos_or_kw_params)
        default = dict(sig.default_init_vars)
        wanted = [k for k in pos[1:] if k not in default]
        required = [k for k in sig.kwonly_params if k not in default]
        args = [UNKNOWN for _ in wanted]
        keys = [(k, UNKNOWN) for k in required]
        p = Proof().at(st, "entry", u.qualname, "external-entry")
        # Each pack name must survive the outer signature. Do not manufacture
        # optional operands already consumed by that signature.
        if packet is not None:
            if not sig.kwarg_name or set(packet).intersection(
                (*sig.pos_or_kw_params, *sig.kwonly_params)
            ):
                self.count["excluded_key"] += 1
                return None
            keys.extend((k, UNKNOWN) for k in packet)
            p = p.at(st, "keyword-witness", "{" + ",".join(packet) + "}", "existential-arguments").via(
                gap="open-keywords"
            )
        # Each optional Boolean of a public entry may be supplied explicitly.
        # Keep its value unknown when routing a conditional name.
        # Leave ordinary library arguments unknown. A name whose optional
        # default controls a fallback mapping is omitted on this one branch.
        defaults_used = {
            n.values[0].id
            for n in members(self.index.node(u))
            if isinstance(n, ast.BoolOp)
            and isinstance(n.op, ast.Or)
            and isinstance(n.values[0], ast.Name)
            and isinstance(n.values[-1], ast.Dict)
            and not n.values[-1].keys
        }
        for k, raw in sig.default_init_vars:
            v = self.default(u, k, raw)
            if k in defaults_used and v.kind == "literal" and v.data is None:
                p = p.via(v, gap="default-guard")
            elif k in sig.pos_or_kw_params + sig.kwonly_params:
                keys.append((k, UNKNOWN))
        ans = self.bind(u, Arguments(tuple(args), tuple(keys), p), receiver, st, Proof(), entry=True)
        if ans is None:
            return None
        env, proof = ans
        if packet is not None:
            residual = env[sig.kwarg_name]
            if tuple(k.data for k, _ in residual.data.entries) != packet:
                return None
        return Frame(u, "host", env, proof, 0)

    def operands(self, f, node, site):
        pos = []
        kw = []
        p = Proof()
        for n in node.args:
            if isinstance(n, ast.Starred):
                v = self.expr(f, n.value)
                if v.kind != "tuple":
                    self.count["unresolved_arity"] += 1
                    return None
                p = p.via(v).at(site, "tuple-expansion", str(len(v.data)))
                pos.append(V("star", tuple(v.data)))
            else:
                pos.append(self.expr(f, n))
        for n in node.keywords:
            v = self.expr(f, n.value)
            if n.arg is None:
                if v.kind != "dict" or not v.data.usable:
                    self.count["unresolved_arity"] += 1
                    return None
                p = p.via(v).at(site, "mapping-expansion", str(len(v.data.entries)))
            kw.append((n.arg, v))
        return Arguments(tuple(pos), tuple(kw), p)

    def at_call(self, f, site, member, args, receiver, reason=None):
        target = member.scope
        p = receiver.proof.via(f.proof)
        if member.guarded or not self.w.lineage_ok(receiver.data.cls):
            p = p.via(gap="conditional-mro")
        if reason:
            p = p.via(gap=reason)
        answer = self.bind(target, args, receiver, site, p)
        if answer is None:
            return None
        env, p = answer
        return Frame(target, receiver.kind, env, p, f.depth + 1)


OBJECTS = ("host", "manager", "item", "graph")
GROUPS = ("tuple", "sequence", "list")


class Flow(Binding):
    """Restricted expression semantics over native source coordinates."""

    def tick(self):
        self.operations += 1
        if self.operations > self.lim.operations:
            self.count["operation_limit"] += 1
            raise Stop

    def truth(self, f, n):
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            t = self.truth(f, n.operand)
            return None if t is None else not t
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            if not isinstance(n.left, (ast.Name, ast.Constant, ast.Attribute)):
                return None
            if not isinstance(n.comparators[0], (ast.Name, ast.Constant, ast.Attribute)):
                return None
            x = self.expr(f, n.left)
            y = self.expr(f, n.comparators[0])
            op = n.ops[0]
            if isinstance(op, (ast.Is, ast.IsNot)):
                if x.kind == "unknown" or y.kind == "unknown":
                    return None
                if x.data is None or y.data is None:
                    return (x.data is y.data) != isinstance(op, ast.IsNot)
            if isinstance(op, (ast.Eq, ast.NotEq)) and x.kind == y.kind == "literal":
                return (x.data == y.data) != isinstance(op, ast.NotEq)
            if isinstance(op, (ast.In, ast.NotIn)) and y.kind == "dict" and x.kind != "unknown":
                found = any(_same_key(a, x) for a, _ in y.data.entries)
                return found != isinstance(op, ast.NotIn)
            return None
        if isinstance(n, (ast.Name, ast.Constant, ast.Attribute)):
            return _truth(self.expr(f, n))
        return None

    def expr(self, f, n):
        self.tick()
        if isinstance(n, ast.Name):
            if n.id in f.env:
                return f.env[n.id]
            c = self.index.symbol(f.unit, n, self.index.classes)
            if c and self.index.unique(c):
                return V("factory", c)
            fn = self.index.symbol(f.unit, n, self.index.functions)
            if fn and not self.w.lens.defs[fn].owner and not self.w.lens.defs[fn].node.decorator_list:
                return V("function", (self.index.functions[fn], {}))
            return UNKNOWN
        if isinstance(n, ast.Constant):
            st = self.index.at(f.unit, n, ir.IRAssignConst, raw=True)
            if isinstance(n.value, str):
                if not st or st.lit_val != n.value:
                    return UNKNOWN
                return V("literal", n.value).at(st, "literal", n.value)
            return _immutable_default(n)
        if isinstance(n, ast.Attribute):
            obj = self.expr(f, n.value)
            if obj.kind in OBJECTS:
                val = obj.data.fields.get(n.attr)
                if val is not None:
                    st = self.index.at(f.unit, n, ir.IRLoadAttr)
                    if not st or st.attr_name != n.attr:
                        return UNKNOWN
                    return val.at(st, "read", n.attr)
                if obj.kind == "host" and obj.data.cls + "." + n.attr == self.root.owner:
                    return V("factory", self.root.owner)
                if obj.kind == "item" and self.index.member(obj.data.cls, n.attr):
                    return V("bound-component", (obj, n.attr, False), obj.proof)
            if obj.kind == "class" and n.attr.isidentifier():
                return V("label", (obj.data, n.attr), obj.proof.via(gap="key-identity"))
            c = self.index.symbol(f.unit, n, self.index.classes)
            if c and self.index.unique(c):
                return V("factory", c)
            return UNKNOWN
        if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
            st = self.index.at(f.unit, n, ir.IRAllocObj, raw=True)
            if len(n.elts) > self.lim.items:
                self.count["item_limit"] += 1
                return UNKNOWN
            if not st or any(isinstance(x, ast.Starred) for x in n.elts):
                return UNKNOWN
            if st.alloc_kind != type(n).__name__.lower() or len(st.elem_vars) != len(n.elts):
                return UNKNOWN
            values = [self.expr(f, x) for x in n.elts]
            kind = (
                "tuple"
                if isinstance(n, ast.Tuple)
                else "list"
                if isinstance(n, ast.List)
                else "sequence"
            )
            if kind == "tuple":
                values = tuple(values)
            return V(kind, values).at(st, "allocate", kind)
        if isinstance(n, ast.Dict):
            st = self.index.at(f.unit, n, ir.IRAllocObj, raw=True)
            if len(n.keys) > self.lim.items:
                self.count["item_limit"] += 1
                return UNKNOWN
            if not st or st.alloc_kind != "dict" or any(k is None for k in n.keys):
                return UNKNOWN
            state = Mapping()
            for key, val in zip(n.keys, n.values, strict=True):
                key = self.expr(f, key)
                if key.kind != "literal":
                    state.usable = False
                self.put(state, key, self.expr(f, val))
            return V("dict", state).at(st, "allocate", "dict")
        if isinstance(n, ast.Call):
            return self.call(f, n)
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.BitOr, ast.Add)):
            a = self.expr(f, n.left)
            b = self.expr(f, n.right)
            st = self.index.at(f.unit, n, ir_ops.IRBinOp, raw=True)
            if not st:
                return UNKNOWN
            wanted = "BIT_OR" if isinstance(n.op, ast.BitOr) else "ADD"
            if st.op.name != wanted:
                return UNKNOWN
            if a.kind in GROUPS or b.kind in GROUPS:
                vals = []
                for v in (a, b):
                    if v.kind in GROUPS:
                        vals.extend(
                            x.with_(v).at(st, "combine", wanted, "other-members") for x in v.data
                        )
                    elif v.kind != "unknown":
                        return UNKNOWN
                return V("sequence", vals)
        if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.Or):
            for x in n.values:
                val = self.expr(f, x)
                if _truth(val) is False:
                    continue
                if _truth(val) is True:
                    return val
                if x is n.values[-1]:
                    return val
                return UNKNOWN
        if isinstance(n, ast.IfExp):
            test = self.truth(f, n.test)
            if test is not None:
                return self.expr(f, n.body if test else n.orelse)
            if all(isinstance(x, ast.Constant) and type(x.value) is str for x in (n.body, n.orelse)):
                return V(
                    "choice",
                    (self.expr(f, n.body), self.expr(f, n.orelse)),
                    Proof(gaps=("branch-condition",)),
                )
            if (
                isinstance(n.body, ast.Call)
                and isinstance(n.body.func, ast.Name)
                and n.body.func.id == "reversed"
                and len(n.body.args) == 1
                and ast.dump(n.body.args[0]) == ast.dump(n.orelse)
            ):
                return self.expr(f, n.body).with_(gap="order-choice")
            return UNKNOWN
        if isinstance(n, ast.Subscript):
            base = self.expr(f, n.value)
            st = self.index.at(f.unit, n, ir.IRLoadSubscr, raw=True)
            if not st:
                return UNKNOWN
            if base.kind in GROUPS and isinstance(n.slice, ast.Slice) and not n.slice.step:
                low = self.expr(f, n.slice.lower) if n.slice.lower else V("literal", 0)
                if n.slice.upper or low.kind != "literal" or type(low.data) is not int:
                    return UNKNOWN
                return V(
                    "list",
                    [x.at(st, "slice", "suffix", "slice-condition") for x in base.data[low.data :]],
                )
            k = self.expr(f, n.slice)
            if (
                base.kind in GROUPS
                and k.kind == "literal"
                and type(k.data) is int
                and -len(base.data) <= k.data < len(base.data)
            ):
                return (
                    base.data[k.data]
                    .with_(base)
                    .at(st, "projection", k.data, "index-availability" if base.kind != "tuple" else None)
                )
            if base.kind == "dict":
                for key, v in base.data.entries:
                    if key.kind != "unknown" and _same_key(key, k):
                        return v.with_(base).at(st, "read-key", "value")
            return UNKNOWN
        if isinstance(n, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return self.comprehension(f, n)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            t = self.truth(f, n)
            return V("literal", t) if t is not None else UNKNOWN
        return UNKNOWN

    def put(self, state, k, v):
        if k.kind == "unknown":
            state.usable = False
        for i, (other, _) in enumerate(state.entries):
            if _same_key(other, k):
                state.entries[i] = (k, v)
                return
        if len(state.entries) >= self.lim.items:
            self.count["item_limit"] += 1
            raise Stop
        state.entries.append((k, v))

    def iterable(self, f, v, site):
        if v.kind == "graph":
            m = self.index.member(v.data.cls, "__iter__")
            if not m or not site:
                return ()
            body = self.at_call(f, site, m, Arguments((), ()), v, "conditional-iteration")
            if not body:
                return ()
            v = self.run(body)
        if v.kind in GROUPS:
            items = v.data
        elif v.kind == "dict":
            items = [k for k, _ in v.data.entries]
        else:
            return ()
        if len(items) > self.lim.items:
            self.count["item_limit"] += 1
            raise Stop
        return tuple(x.with_(v) for x in items)

    def comprehension(self, f, node):
        if len(node.generators) != 1 or node.generators[0].is_async:
            return UNKNOWN
        g = node.generators[0]
        raw = self.expr(f, g.iter)
        site = self.index.at(f.unit, node, ir.IRCallStmt, raw=True)
        if not site:
            return UNKNOWN
        unit = f.unit
        if isinstance(node, ast.GeneratorExp):
            unit = self.w.units.get(site.generator_body)
            if (
                not unit
                or unit.parent_scope_id != f.unit.scope_id
                or site.func_var != "$opaque_GeneratorExp"
            ):
                return UNKNOWN
        else:
            d = self.index.one(f.unit, site.func_var)
            if isinstance(d, ir.IRFuncDef):
                unit = self.w.units.get(d.child_scope_id)
                if (
                    not unit
                    or unit.parent_scope_id != f.unit.scope_id
                    or _span(d) != _span(site)
                    or not d.target_var.startswith("$")
                ):
                    self.count["unverified_comprehension"] += 1
                    return UNKNOWN
            elif site.func_var not in ("$opaque_ListComp", "$opaque_SetComp"):
                return UNKNOWN
        items = self.iterable(f, raw, site)
        if not items:
            return V("sequence", [])
        scope = Frame(unit, f.mode, dict(f.env), f.proof, f.depth + 1)
        out = []
        for x in items:
            if not self.assign(scope, g.target, x):
                continue
            if any(self.truth(scope, k) is False for k in g.ifs):
                continue
            value = self.expr(scope, node.elt)
            if isinstance(node, ast.GeneratorExp):
                y = self.index.at(unit, node.elt, ir.IRYieldStmt, raw=True)
                if not y:
                    self.count["missing_generator_yield"] += 1
                    continue
            issue = "filter-condition" if g.ifs else None
            out.append(value.with_(x).at(site, "comprehension", type(node).__name__, issue))
        return V("list" if isinstance(node, ast.ListComp) else "sequence", out)

    def assign(self, f, n, v):
        if isinstance(n, ast.Name):
            f.env[n.id] = v
            return True
        if isinstance(n, ast.Attribute):
            obj = self.expr(f, n.value)
            if obj.kind not in OBJECTS:
                return False
            st = self.index.at(f.unit, n, ir.IRStoreAttr)
            if not st or st.attr_name != n.attr:
                obj.data.fields.pop(n.attr, None)
                return False
            if v.kind == "dict" and v.data.forwarded:
                # Record a conditional escape instead of granting immutability.
                v = v.with_(gap="mapping-escape")
                for k, val in tuple(f.env.items()):
                    if val.kind == "dict" and val.data is v.data:
                        f.env[k] = v
            obj.data.fields[n.attr] = v.at(st, "store", n.attr)
            return True
        if isinstance(n, (ast.Tuple, ast.List)):
            if v.kind not in GROUPS or len(v.data) != len(n.elts):
                for dest in n.elts:
                    self.assign(f, dest, UNKNOWN)
                return False
            return all(
                self.assign(f, dest, val.with_(v)) for dest, val in zip(n.elts, v.data, strict=True)
            )
        if isinstance(n, ast.Subscript):
            base = self.expr(f, n.value)
            place = self.index.at(f.unit, n, ir.IRStoreSubscr, raw=True)
            if base.kind == "dict":
                if base.data.forwarded:
                    base.data.usable = False
                    self.count["pack_mutation"] += 1
                    return False
                if not place:
                    return False
                key = self.expr(f, n.slice)
                self.put(base.data, key, v.at(place, "store-key", "value"))
                return True
            if (
                base.kind == "list"
                and isinstance(n.slice, ast.Slice)
                and v.kind == "list"
                and not v.data
            ):
                cut = self.expr(f, n.slice.lower)
                if (
                    cut.kind == "literal"
                    and type(cut.data) is int
                    and not n.slice.upper
                    and not n.slice.step
                ):
                    del base.data[cut.data :]
                    return True
            if base.kind == "list":
                base.data.clear()
        return False


class Calls(Flow):
    def primitive(self, f, key, site, a):
        pos, kw, p = a
        if any(v.kind == "star" for v in pos):
            return UNKNOWN
        if key == "getattr" and len(pos) in (2, 3) and not kw and pos[0].kind == "item":
            if len(pos) == 3 and not (pos[2].kind == "literal" and pos[2].data is None):
                return UNKNOWN
            keys = pos[1].data if pos[1].kind == "choice" else (pos[1],)
            options = []
            for k in keys:
                if (
                    k.kind != "literal"
                    or type(k.data) is not str
                    or not k.data.isidentifier()
                    or not k.proof.path
                ):
                    continue
                obj = pos[0]
                if not self.index.member(obj.data.cls, k.data):
                    continue
                path = obj.proof.via(k, pos[1]).at(site, "getattr", k.data, "attribute-present")
                options.append(V("bound-component", (obj, k.data, True), path))
            if not options:
                self.count["unresolved_member"] += 1
                return UNKNOWN
            return options[0] if len(options) == 1 else V("choice", tuple(options))
        if key in ("tuple", "list", "set", "reversed", "enumerate", "sorted", "iter") and not kw:
            if not pos and key in ("tuple", "list", "set"):
                return V(
                    "list" if key == "list" else "tuple" if key == "tuple" else "sequence",
                    () if key == "tuple" else [],
                )
            if len(pos) != 1:
                return UNKNOWN
            source = pos[0]
            if source.kind not in (*GROUPS, "dict", "graph"):
                return UNKNOWN
            values = self.iterable(f, source, site)
            if key == "enumerate":
                values = tuple(V("tuple", (V("literal", i), v), v.proof) for i, v in enumerate(values))
            if key == "reversed":
                values = tuple(reversed(values))
            out = [
                v.at(site, "sequence", key, "ordering" if key in ("sorted", "reversed") else None)
                for v in values
            ]
            if key == "tuple":
                return V("tuple", tuple(out))
            return V("list" if key in ("list", "sorted") else "sequence", out)
        if key == "len" and not kw and len(pos) == 1 and pos[0].kind in GROUPS:
            return V("literal", len(pos[0].data))
        if key == "dict" and len(pos) <= 1:
            d = Mapping()
            if pos:
                if pos[0].kind == "dict":
                    d = Mapping(list(pos[0].data.entries), pos[0].data.usable)
                elif pos[0].kind in GROUPS:
                    for v in pos[0].data:
                        if v.kind != "tuple" or len(v.data) != 2:
                            return UNKNOWN
                        k, x = v.data
                        self.put(d, k, x.with_(v).at(site, "map-value", "pair", "key-survival"))
                else:
                    return UNKNOWN
            for k, v in kw:
                if k is None:
                    if v.kind != "dict" or not v.data.usable:
                        return UNKNOWN
                    for name, x in v.data.entries:
                        self.put(d, name, x)
                else:
                    self.put(d, V("literal", k), v)
            return V("dict", d, p).at(site, "mapping", "dict")
        return UNKNOWN

    def container(self, f, obj, key, site, a):
        pos, kw, _ = a
        if (
            obj.kind == "dict"
            and obj.data.forwarded
            and key in ("clear", "update", "pop", "setdefault", "__setitem__", "__delitem__", "popitem")
        ):
            obj.data.usable = False
            self.count["pack_mutation"] += 1
            return UNKNOWN
        if kw or any(v.kind == "star" for v in pos):
            return UNKNOWN
        if obj.kind == "dict":
            d = obj.data
            if key in ("values", "items", "keys") and not pos:
                if key == "values":
                    entries = [v for _, v in d.entries]
                if key == "keys":
                    entries = [k for k, _ in d.entries]
                if key == "items":
                    entries = [V("tuple", z) for z in d.entries]
                return V("sequence", [x.with_(obj).at(site, "mapping-view", key) for x in entries])
            if key in ("setdefault", "pop", "clear", "update"):
                d.usable = False
                if key == "clear":
                    d.entries.clear()
                if key == "setdefault" and len(pos) in (1, 2):
                    k = pos[0]
                    if k.kind == "unknown":
                        return UNKNOWN
                    for old, val in d.entries:
                        if _same_key(k, old):
                            return val
                    v = pos[1] if len(pos) == 2 else NONE
                    keyv = k.with_(f.proof, obj).at(site, "key-install", key, "key-survival")
                    self.put(d, keyv, v)
                    return v
            return UNKNOWN
        if obj.kind == "list":
            if key == "append" and len(pos) == 1:
                if len(obj.data) >= self.lim.items:
                    self.count["item_limit"] += 1
                    raise Stop
                v = pos[0].with_(f.proof, obj).at(site, "append", "list", "mutable-collection")
                obj.data.append(v)
                if v.kind == "item":
                    self.count["component_appends"] += 1
                return NONE
            if key == "clear" and not pos:
                obj.data.clear()
            if key == "pop" and not pos and obj.data:
                return obj.data.pop().at(site, "take", "pop")
            if key == "reverse" and not pos:
                obj.data.reverse()
            if key in ("remove", "sort", "extend", "insert"):
                obj.data.clear()
        return UNKNOWN

    def construct(self, f, site, factory, a):
        cls = factory.data
        if cls not in self.index.classes or not self.index.unique(cls):
            return UNKNOWN
        if site.stmt_id == self.install.statement and cls == self.root.owner:
            role = "manager"
        elif factory.kind == "class" and cls == self.root.cls:
            role = "item"
        elif f.mode in ("manager", "graph") and (
            any(_live(x) for x in a.pos) or f.mode == "graph" and cls in self.auxiliary
        ):
            role = "graph"
            self.auxiliary.add(cls)
        else:
            return UNKNOWN
        if any("__new__" in self.w.index.writes.get(c, ()) for c in self.w.order(cls)):
            self.count["custom_new"] += 1
            return UNKNOWN
        member = self.index.member(cls, "__init__")
        body = Obj(cls)
        p = factory.proof.via(f.proof)
        if role == "graph":
            for v in a.pos:
                if _live(v):
                    p = p.via(v)
        p = p.at(site, "construct" if role == "item" else role + "-new", cls)
        receiver = V(role, body, p)
        if role == "manager":
            root = self.root
            x = V("reference" if root.literal else "class", root.cls, root.proof)
            body.fields[root.field] = V("sequence", [x], root.proof)
        if not member:
            if (
                any("__init__" in self.w.index.writes.get(c, ()) for c in self.w.order(cls))
                or not self.w.lineage_ok(cls)
                or a.pos
                or a.kw
            ):
                self.count["no_initializer"] += 1
                return UNKNOWN
            self.count["implicit_init"] += 1
            return receiver.at(site, "object-init", cls)
        child = self.at_call(f, site, member, a, receiver)
        if not child:
            return UNKNOWN
        result = replace(receiver, proof=child.proof)
        if role == "item":
            self.count["constructions"] += 1
            self.emit(f, site, member.scope, "collection_construct", child.proof)
            return result.with_(gap="initialization-completes")
        self.run(child)
        return result

    def member_call(self, f, site, obj, key, a, dynamic=False):
        if key in obj.data.fields:
            return UNKNOWN
        member = self.index.member(obj.data.cls, key)
        if not member:
            if obj.kind == "item":
                self.count["unresolved_member"] += 1
            return UNKNOWN
        if self.index.replaced(obj.data.cls, key, None):
            self.count["member_reassigned"] += 1
            return UNKNOWN
        if obj.kind == "host":
            return UNKNOWN
        if obj.kind == "item" and f.mode not in ("manager", "host", "graph"):
            return UNKNOWN
        child = self.at_call(f, site, member, a, obj, "receiver-live")
        if not child:
            return UNKNOWN
        if obj.kind == "item":
            self.emit(
                f,
                site,
                member.scope,
                "collection_getattr" if dynamic else "collection_method",
                child.proof,
            )
            if self.lim.delegates:
                self.follow(child, obj, self.lim.delegates, frozenset())
            # An installed item may register itself in another collection.
            # Ordinary service bodies are outside this verifier's scope.
            if not self.installer(member.scope):
                return UNKNOWN
        return self.run(child)

    def follow(self, f, receiver, depth, seen):
        """Optional source-only walk of direct first-formal calls.

        This walk has no effects on the collection interpreter. It uses the
        existing receiver, never a guessed subclass. A helper's conditional
        execution stays an explicit gap. Unsupported unpacks are refused.
        """
        u = f.unit
        name = first(u)
        if not depth or u.scope_id in seen or not name or self.w.binding.get((u.scope_id, name)):
            return
        if f.get(name).data is not receiver.data:
            return
        node = self.index.node(u)
        if not node:
            return
        seen = seen | {u.scope_id}
        for call in self._direct_calls(f, node.body, name):
            self.tick()
            site = self.index.call(u, call)
            if not site:
                continue
            load = self.index.one(u, site.func_var)
            if not isinstance(load, ir.IRLoadAttr) or load.base_var != name:
                continue
            key = load.attr_name
            if key.startswith("__") or key in receiver.data.fields:
                continue
            target = self.index.member(receiver.data.cls, key)
            if not target or target.scope.scope_id in seen:
                continue
            if self.index.replaced(receiver.data.cls, key, None):
                continue
            args = self._direct_shape(f, call, site)
            if args is None:
                continue
            proxy = receiver.at(site, "same-receiver", receiver.data.cls, "delegate-condition")
            child = self.at_call(f, site, target, args, proxy)
            if not child:
                continue
            self.emit(f, site, target.scope, "collection_delegate", child.proof)
            if depth > 1:
                self.follow(child, receiver, depth - 1, seen)

    def _direct_calls(self, f, body, name):
        def condition(n):
            if isinstance(n, ast.Constant):
                return _truth(_immutable_default(n))
            if isinstance(n, ast.Name) and not self.w.binding.get((f.unit.scope_id, n.id)):
                return _truth(f.get(n.id))
            return None

        def expression(n):
            if isinstance(
                n,
                (
                    ast.Lambda,
                    ast.FunctionDef,
                    ast.AsyncFunctionDef,
                    ast.ClassDef,
                    ast.ListComp,
                    ast.DictComp,
                    ast.SetComp,
                    ast.GeneratorExp,
                ),
            ):
                return
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == name
            ):
                yield n
            if isinstance(n, ast.IfExp):
                test = condition(n.test)
                yield from expression(n.test)
                if test is not False:
                    yield from expression(n.body)
                if test is not True:
                    yield from expression(n.orelse)
            else:
                for ch in ast.iter_child_nodes(n):
                    yield from expression(ch)

        for n in body:
            if isinstance(n, ast.If):
                test = condition(n.test)
                yield from expression(n.test)
                if test is not False:
                    yield from self._direct_calls(f, n.body, name)
                if test is not True:
                    yield from self._direct_calls(f, n.orelse, name)
                if test is True and any(isinstance(t, (ast.Return, ast.Raise)) for t in n.body):
                    break
                if test is False and any(isinstance(t, (ast.Return, ast.Raise)) for t in n.orelse):
                    break
            elif isinstance(n, (ast.Expr, ast.Assign, ast.Return)):
                if n.value:
                    yield from expression(n.value)
            if isinstance(n, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
                break

    def _direct_shape(self, f, node, site):
        def read(n):
            if isinstance(n, ast.Name) and not self.w.binding.get((f.unit.scope_id, n.id)):
                return f.get(n.id)
            if isinstance(n, ast.Constant):
                return _immutable_default(n)
            return UNKNOWN

        pos = []
        kw = []
        p = Proof()
        for n in node.args:
            if isinstance(n, ast.Starred):
                v = read(n.value)
                if v.kind != "tuple":
                    self.count["unresolved_arity"] += 1
                    return None
                pos.append(V("star", v.data))
                p = p.via(v).at(site, "tuple-expansion", len(v.data))
            else:
                pos.append(read(n))
        for n in node.keywords:
            if n.arg is None:
                # This side walk does not replay arbitrary mapping mutation.
                self.count["unresolved_arity"] += 1
                return None
            kw.append((n.arg, read(n.value)))
        return Arguments(tuple(pos), tuple(kw), p)

    def installer(self, u):
        return any(
            isinstance(s, ir.IRCallStmt)
            and len(s.pos_args) == 1
            and s.pos_args[0] == (first(u), False)
            and isinstance((load := self.index.one(u, s.func_var)), ir.IRLoadAttr)
            and load.attr_name == "append"
            for s in u.stmts
        )

    def call(self, f, node):
        site = self.index.call(f.unit, node)
        if not site:
            self.count["unaligned_call"] += 1
            return UNKNOWN
        func = node.func
        obj = None
        if isinstance(func, ast.Attribute):
            obj = self.expr(f, func.value)
            target = UNKNOWN
            if obj.kind == "host" and obj.data.cls + "." + func.attr == self.root.owner:
                target = V("factory", self.root.owner)
            elif obj.kind == "unknown":
                cls = self.index.symbol(f.unit, func, self.index.classes)
                if cls:
                    target = V("factory", cls)
        else:
            target = self.expr(f, func)
        args = self.operands(f, node, site)
        if args is None:
            return UNKNOWN
        if target.kind in ("class", "factory"):
            return self.construct(f, site, target, args)
        if obj is not None:
            if obj.kind in OBJECTS:
                return self.member_call(f, site, obj, func.attr, args)
            if obj.kind in (*GROUPS, "dict"):
                return self.container(f, obj, func.attr, site, args)
            return UNKNOWN
        if target.kind == "function":
            u, capture = target.data
            if not any(_live(x) for x in args.pos) and not capture:
                return UNKNOWN
            p = f.proof
            for x in args.pos:
                if _live(x):
                    p = p.via(x)
            answer = self.bind(u, args, None, site, p)
            if not answer:
                return UNKNOWN
            env, p = answer
            return self.run(Frame(u, f.mode, {**capture, **env}, p, f.depth + 1))
        if target.kind in ("bound-component", "choice"):
            opts = target.data if target.kind == "choice" else (target,)
            for selected in opts:
                if selected.kind != "bound-component":
                    continue
                recv, key, dynamic = selected.data
                self.member_call(f, site, recv.with_(selected), key, args, dynamic)
            return UNKNOWN
        if isinstance(func, ast.Name):
            name = func.id
            if name in f.env:
                return UNKNOWN
            if self.index.builtin(f.unit, name):
                return self.primitive(f, name, site, args)
            if len(args.pos) == 1 and not args.kw and args.pos[0].kind == "reference":
                handler = self.index.extern(f.unit, func)
                if handler:
                    if ":" in self.root.literal and (
                        handler == "pydoc.locate"
                        or handler.rsplit(".", 1)[-1] in ("import_dotted_path", "import_string")
                    ):
                        return UNKNOWN
                    p = (
                        args.pos[0]
                        .proof.via(f.proof)
                        .at(site, "resolve-symbol", handler, "external-symbol-resolution")
                    )
                    return V("class", args.pos[0].data, p)
                self.count["foreign_resolver"] += 1
        return UNKNOWN


class Trial(Calls):
    def __init__(self, scanner, root, install):
        self.scanner = scanner
        self.index = scanner.index
        self.count = scanner.count
        self.lim = scanner.limits
        self.w = scanner.world
        self.root = root
        self.install = install
        self.active = set()
        self.operations = 0
        self.contexts = 0
        self.rows = []
        self.full = {}
        self.auxiliary = set()

    def emit(self, f, site, target, family, proof):
        self.count["considered"] += 1
        if f.unit.qualname not in self.index.functions:
            return
        if not _public(norm(f.unit.qualname)) or not _public(norm(target.qualname)):
            self.count["foreign_endpoint"] += 1
            return
        if not proof.path or proof.path[-1] != Step("bind", site.stmt_id, target.qualname):
            self.count["unsigned_target"] += 1
            return
        steps = {s.operation for s in proof.path}
        if not {"class", "collection", "construct", "bind"} <= steps:
            self.count["unrooted"] += 1
            return
        if self.root.literal and "resolve-symbol" not in steps:
            self.count["unresolved_reference"] += 1
            return
        for step in proof.path:
            pair = self.w.layout.get(step.site)
            if (
                not pair
                or pair[0].module_qualname in self.w.tainted
                or not production(pair[0].module_qualname)
            ):
                self.count["foreign_site"] += 1
                return
        path = proof.path
        if len(path) > self.lim.path:
            path = self.summarize(path)
            if len(path) > self.lim.path:
                self.count["path_limit"] += 1
                return
            self.count["summarized"] += 1
        row = Candidate(
            f.unit.qualname,
            target.qualname,
            _span(site),
            site.stmt_id,
            family,
            "structural",
            path,
            proof.gaps,
        )
        self.rows.append(row)
        self.full[row] = proof.path

    def summarize(self, path):
        # Keep every native binder, lexical root, installed item and dispatch.
        # The complete expansion of helper-level transfers is regenerated before
        # comparison. The digest is a commitment to the *whole* proof, with no
        # build-local IDs. A submitted digest cannot inject a value or an edge.
        data = []
        for op, sid, label in path:
            u, t = self.w.layout[sid]
            data.append((op, norm(u.qualname), type(t).__name__, _span(t), norm(label)))
        key = hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()
        keep = {
            "class",
            "collection",
            "qualified-name",
            "entry-shape",
            "keyword-witness",
            "bind",
            "manager-new",
            "mapping-expansion",
            "tuple-expansion",
            "resolve-symbol",
            "map-value",
            "combine",
            "mapping-view",
            "key-install",
            "append",
            "slice",
            "iterate",
            "projection",
            "construct",
            "getattr",
            "literal",
            "default",
            "with-body",
            "same-receiver",
        }
        kept = [s for s in path if s.operation in keep]
        pivot = next(s for s in path if s.operation == "collection")
        kept.insert(kept.index(pivot) + 1, Step("full-path", pivot.site, key))
        return tuple(kept)

    def block(self, f, body):
        for n in body:
            self.tick()
            if isinstance(n, ast.Assign):
                v = self.expr(f, n.value)
                for dst in n.targets:
                    self.assign(f, dst, v)
            elif isinstance(n, ast.AugAssign):
                self.assign(f, n.target, UNKNOWN)
            elif isinstance(n, ast.Delete):
                for dst in n.targets:
                    self.assign(f, dst, UNKNOWN)
            elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
                self.expr(f, n.value)
            elif isinstance(n, ast.FunctionDef):
                site = self.index.at(f.unit, n, ir.IRFuncDef)
                if not site or n.decorator_list:
                    continue
                u = self.w.units.get(site.child_scope_id)
                if not u or u.parent_scope_id != f.unit.scope_id:
                    continue
                self.index.nodes[u.scope_id] = n
                f.env[n.name] = V("function", (u, {k: f.get(k) for k in u.free_vars}))
            elif isinstance(n, ast.For):
                seq = self.expr(f, n.iter)
                init = self.index.at(
                    f.unit, n.iter, ir_ops.IRUnaryOp, raw=True, test=lambda x: x.op.name == "ITER_INIT"
                )
                step = self.index.at(
                    f.unit, n, ir_ops.IRUnaryOp, raw=True, test=lambda x: x.op.name == "ITER_NEXT"
                )
                if not init or not step or step.operand_var != init.target:
                    self.count["unaligned_loop"] += 1
                    continue
                for val in self.iterable(f, seq, init):
                    v = val.at(step, "iterate", "member", "iteration-reached")
                    if not self.assign(f, n.target, v):
                        continue
                    result = self.block(f, n.body)
                    if result is not None:
                        return result
            elif isinstance(n, (ast.If, ast.While)):
                status = self.truth(f, n.test)
                branch = n.orelse if status is False else n.body
                if status is None:
                    f.proof = f.proof.via(gap="branch-condition")
                    # A guard may return early. Continue only on its other arm.
                    if branch and isinstance(
                        branch[0], (ast.Return, ast.Raise, ast.Continue, ast.Break)
                    ):
                        if isinstance(branch[0], ast.Return) and branch[0].value:
                            candidate = self.expr(f, branch[0].value)
                            if _live(candidate):
                                return candidate.with_(f.proof)
                        branch = n.orelse
                result = self.block(f, branch)
                if result is not None and status is not None:
                    return result
                if result is not None and _live(result):
                    return result.with_(f.proof)
            elif isinstance(n, ast.With):
                # Entering a context is a conditional control dependency only.
                # Never invent a value for its optional bound variable.
                for item in n.items:
                    if not isinstance(item.context_expr, ast.Call):
                        break
                    host = self.index.call(f.unit, item.context_expr)
                    if not host:
                        break
                    if item.optional_vars:
                        self.assign(f, item.optional_vars, UNKNOWN)
                    f.proof = f.proof.at(host, "with-body", "normal-entry", "context-entered")
                else:
                    result = self.block(f, n.body)
                    if result is not None:
                        return result
            elif isinstance(n, ast.Try):
                f.proof = f.proof.via(gap="normal-completion")
                result = self.block(f, n.body)
                if result is None and n.orelse:
                    result = self.block(f, n.orelse)
                if n.finalbody:
                    override = self.block(f, n.finalbody)
                    if override is not None:
                        return override
                if result is not None:
                    return result
            elif isinstance(n, ast.Return):
                result = self.expr(f, n.value) if n.value else NONE
                return result.with_(f.proof)
            elif isinstance(n, (ast.Raise, ast.Break, ast.Continue)):
                return UNKNOWN
        return None

    def run(self, f):
        if f.depth > self.lim.depth:
            self.count["depth_limit"] += 1
            raise Stop
        if f.unit.scope_id in self.active:
            self.count["recursion_refused"] += 1
            return UNKNOWN
        self.contexts += 1
        if self.contexts > self.lim.contexts:
            self.count["context_limit"] += 1
            raise Stop
        node = self.index.node(f.unit)
        if not node:
            return UNKNOWN
        self.active.add(f.unit.scope_id)
        self.count["entered"] += 1
        try:
            result = self.block(f, node.body)
            return result if result is not None else UNKNOWN
        finally:
            self.active.remove(f.unit.scope_id)

    def launch(self, packet):
        direct = not self.install.name
        host = V("manager" if direct else "host", Obj(self.install.host))
        if direct:
            self_ref = V("reference" if self.root.literal else "class", self.root.cls, self.root.proof)
            host.data.fields[self.root.field] = V("sequence", [self_ref], self.root.proof)
        entry = self.index.functions[self.install.entry]
        f = self.entry(entry, host, packet, "producer")
        if not f:
            return ()
        if direct:
            f.mode = "manager"
            f.proof = f.proof.via(gap="external-owner")
        self.run(f)
        installed = host if direct else host.data.fields.get(self.install.name)
        if not installed or installed.kind != "manager" or installed.data.cls != self.root.owner:
            return tuple(self.rows)
        live = any(x.kind == "list" and _live(x) for x in host.data.fields.values())
        live = live or any(_live(x) and x.kind == "list" for x in installed.data.fields.values())
        if not live:
            return tuple(self.rows)
        for u in self.index.methods(self.install.host):
            if u is entry:
                continue
            fields = host.data.fields.keys() if direct else (self.install.name,)
            if not any(
                isinstance(s, ir.IRLoadAttr) and s.base_var == first(u) and s.attr_name in fields
                for s in u.stmts
            ):
                continue
            # A separate open entry cannot observe writes produced during a
            # sibling query. Copy only the local graph of synthetic carriers.
            nextframe = self.entry(u, fork(host), None, "reader")
            if not nextframe:
                continue
            if direct:
                nextframe.mode = "manager"
            nextframe.proof = nextframe.proof.via(gap="lifecycle-order")
            self.run(nextframe)
        return tuple(self.rows)


def _rank(row):
    return (len(row.gaps), len(row.path), row.family, row.gaps, row.path)


def _identity(row):
    return (row.caller, row.span, row.statement, row.target)


class Scanner:
    """Per-revision producer path search. No evidence is stored in the World."""

    def __init__(self, world, limits=Limits()):
        self.world = world
        self.limits = limits
        self.count = Counter()
        self.stats = self.count
        self.index = Index(world, limits, self.count)
        self.origins = defaultdict(set)
        self.support = {}
        self.full = {}
        self.witnesses = {}
        self.focus = None
        self.finished = False
        self.out = {}
        self.roots = ()

    def eligible(self, site):
        return self.focus is None or site in self.focus

    def packets(self, root, start):
        entry = self.index.functions[start.entry]
        sig = entry.param_sig
        if not sig.kwarg_name or not any(
            isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id == sig.kwarg_name
            for n in members(self.index.node(entry))
        ):
            yield None
            return
        # Admit an unknown formal only under a common native witness.
        # Start with a nonempty fresh-key completion. Completion with no extra
        # keys remains existential and never acquires a concrete unpack tag.
        m = self.index.member(root.cls, "__init__")
        target = m.scope.param_sig if m else None
        used = set(_bound_names(sig))
        if target:
            used.update(_bound_names(target))
        key = "_open_argument"
        while key in used:
            key += "_"
        choices = [(key,), ()]
        if target:
            defaults = dict(target.default_init_vars)
            pos = target.pos_or_kw_params
            keys = tuple(k for k in target.kwonly_params if k not in defaults)
            for n in range(len(pos), -1, -1):
                needed = tuple(k for k in pos[n:] if k not in defaults) + keys
                if needed:
                    choices.append(needed)
        for j, packet in enumerate(dict.fromkeys(choices)):
            if j >= self.limits.shapes:
                self.count["shape_limit"] += 1
                return
            yield packet

    def scan(self, focus=None):
        if self.finished:
            raise RuntimeError("use a fresh Scanner for each scan")
        self.finished = True
        if focus is not None:
            self.focus = frozenset(focus)
        if self.focus == frozenset():
            return ()
        self.roots = tuple(self.index.roots())
        for root in self.roots:
            for start in self.index.starts(root):
                self.count["connected_roots"] += 1
                for packet in self.packets(root, start):
                    self.count["searched"] += 1
                    engine = Trial(self, root, start)
                    try:
                        rows = engine.launch(packet)
                    except Stop:
                        continue
                    finally:
                        self.count["operations"] += engine.operations
                    if not rows:
                        continue
                    self.count["supported_roots"] += 1
                    for row in rows:
                        key = _identity(row)
                        self.count["candidate_paths"] += 1
                        self.full[row] = engine.full[row]
                        self.origins[key].add((root.owner, root.field, root.cls))
                        root_key = (*key, root.owner, root.field, root.cls)
                        if root_key not in self.support or _rank(row) < _rank(self.support[root_key]):
                            self.support[root_key] = row
                            self.witnesses[root_key] = packet
                        if key not in self.out or _rank(row) < _rank(self.out[key]):
                            self.out[key] = row
                    break
        # Apply request addresses strictly after generation and ranking. A
        # requested target never changes the selected argument witness.
        self.count["enumerated"] = len(self.out)
        self.count["existential"] = sum("existential-arguments" in v.gaps for v in self.out.values())
        self.count["fully_shaped"] = len(self.out) - self.count["existential"]
        rows = tuple(sorted(row for row in self.out.values() if self.eligible(row.statement)))
        self.count["rows"] = len(rows)
        return rows


def scan(world, focus=None, limits=Limits()):
    """Produce source-conditional sketches with the relay candidate schema."""
    return Scanner(world, limits).scan(focus)
