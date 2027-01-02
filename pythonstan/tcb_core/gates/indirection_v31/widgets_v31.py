"""Conditional paths from real class-level callable writes to callbacks.

Each trial carries one signed class member. Synthetic object tokens are confined
to this source search. A bound shape is a compatibility check, never a new fact.
Local constructor uses, external owner entry and external parameter templates
have different activation records and can be enabled independently by tier.
"""

from __future__ import annotations

import ast
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates.indirection_v31.branch_state import BranchValue, fork
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.indirection_v31.route_labels import stable
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import norm
from pythonstan.tcb_core.gates.witness_family_v31 import _public
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.gates.witness_world_v31 import _c3
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
    CallBindingError,
    CallBindProcessor,
    KeywordExpansion,
    StarredArgument,
)

CHANNEL = "widgets"


@dataclass(frozen=True, slots=True)
class Limits:
    templates: int = 0
    callbacks: int = 0
    elements: int = 0
    depth: int = 10
    width: int = 64
    path: int = 64
    arity: int = 96
    roots: int = 256
    contexts: int = 256
    operations: int = 2400
    packets: int = 6
    positions: int = 3

    def __post_init__(self):
        if any(
            type(getattr(self, k)) is not int
            or getattr(self, k) < int(k not in ("templates", "callbacks", "elements"))
            for k in self.__dataclass_fields__
        ):
            raise ValueError("positive integer limits and nonnegative templates required")
        if self.templates > 2 or self.path > 64 or self.callbacks > 1 or self.elements > 1:
            raise ValueError(
                "two template tiers, one optional delegation and element traversal, 64 path steps"
            )


DISCOVERY = Limits(templates=1, callbacks=1, elements=1)


class Reject(Exception):
    """An incomplete or contradicted path is discarded."""


@dataclass(frozen=True, slots=True)
class Proof:
    path: tuple = ()
    gaps: tuple = ()

    def add(self, *sources, gap=None):
        steps = list(self.path)
        gaps = set(self.gaps)
        for x in sources:
            if x is None:
                continue
            if isinstance(x, Step):
                steps.append(x)
            else:
                p = x if isinstance(x, Proof) else x.proof
                steps.extend(p.path)
                gaps.update(p.gaps)
        if gap:
            gaps.add(gap)
        return Proof(tuple(dict.fromkeys(steps)), tuple(sorted(gaps)))

    def at(self, site, op, label, gap=None):
        return self.add(Step(op, site.stmt_id, str(label)), gap=gap)


@dataclass(slots=True, eq=False)
class Obj(BranchValue):
    cls: str
    role: str
    fields: dict = field(default_factory=dict)
    token: int = 0
    transferred: bool = False

    def fork(self, visit):
        return replace(self, fields=visit(self.fields))


@dataclass(slots=True, eq=False)
class Mapping(BranchValue):
    items: dict = field(default_factory=dict)
    usable: bool = True
    proof: Proof = Proof()

    def fork(self, visit):
        return replace(self, items=visit(self.items))


@dataclass(frozen=True, slots=True, eq=False)
class Value(BranchValue):
    kind: str = "unknown"
    data: object = None
    proof: Proof = Proof()
    origin: int = 0

    def fork(self, visit):
        return replace(self, data=visit(self.data))

    def via(self, *links, gap=None):
        return replace(self, proof=self.proof.add(*links, gap=gap))

    def at(self, site, op, label, gap=None):
        return replace(self, proof=self.proof.at(site, op, label, gap))


UNKNOWN = Value()
NONE = Value("literal", None)


def mapping(items=(), proof=Proof()):
    return Value("mapping", Mapping(dict(items), True, proof), proof)


def role(v):
    return v.data.role if v.kind == "object" else ""


def literal(n):
    if isinstance(n, ast.Constant) and type(n.value) in (bool, int, float, str, bytes, type(None)):
        return Value("literal", n.value)
    if isinstance(n, ast.Tuple) and not any(isinstance(x, ast.Starred) for x in n.elts):
        return Value("tuple", tuple(literal(x) for x in n.elts))
    return UNKNOWN


def params(u):
    s = u.param_sig
    return (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params) if s else ()


def defaults(n):
    positional = n.args.posonlyargs + n.args.args
    ans = {
        a.arg: v
        for a, v in zip(
            positional[len(positional) - len(n.args.defaults) :], n.args.defaults, strict=True
        )
    }
    ans.update(
        {a.arg: v for a, v in zip(n.args.kwonlyargs, n.args.kw_defaults, strict=True) if v is not None}
    )
    return ans


class Packet(NamedTuple):
    positional: int | None
    keys: tuple | None


class Args(NamedTuple):
    pos: tuple = ()
    kw: tuple = ()
    proof: Proof = Proof()


@dataclass(slots=True)
class Frame:
    unit: object
    env: dict
    proof: Proof
    stage: str
    depth: int = 0
    bridges: tuple = ()
    active: tuple = ()
    token: int = 0
    consuming: int = -1


class Root(NamedTuple):
    owner: str
    declared: str
    key: str
    handler: str
    node: object
    site: object
    proof: Proof


class Provider(NamedTuple):
    carrier: str
    attr: str
    param: str
    store: object
    init: object
    unit: object
    call: object
    cls: str
    proof: Proof


class Entry(NamedTuple):
    tier: int
    unit: object
    formal: str = ""
    carrier: object = None
    slot: str = ""


class Index:
    """Unique source spans, checked imports, C3 lookup and physical writes."""

    def __init__(self, w, limits, count):
        self.w = w
        self.limits = limits
        self.count = count
        self.stmts = {}
        self.definition = {}
        self.binder = CallBindProcessor()
        self.modules = {}
        self.stars = defaultdict(list)
        self.orders = {}
        self.names = Counter(norm(u.qualname) for u in w.units.values())
        self.funcs = {}
        self.classes = {}
        self.assignments = {}
        self.locals = defaultdict(list)
        self.protocols = defaultdict(list)
        self.providers = defaultdict(list)
        self._entry_cache = {}
        self._attrs = {}
        self._exports = {}
        self.replaced = set()
        for u in w.units.values():
            if u.module_qualname in w.tainted or not _public(norm(u.module_qualname)):
                continue
            if self.names[norm(u.qualname)] != 1 or u.qualname in w.lens.ambiguous:
                continue
            if u.kind is ir.ScopeKind.MODULE:
                self.modules[norm(u.module_qualname)] = u
                self.stars[u.module_qualname] = [
                    s for s in u.stmts if isinstance(s, ir.IRImportStmt) and s.imported_symbol == "*"
                ]
            if (
                u.kind is ir.ScopeKind.CLASS
                and w.classes.get(u.qualname) is u
                and u.qualname in w.definitions
            ):
                self.classes[u.qualname] = u
            if (
                u.kind is ir.ScopeKind.FUNCTION
                and u.qualname in w.lens.defs
                and _public(norm(u.qualname))
            ):
                node = w.lens.defs[u.qualname].node
                if isinstance(node, ast.FunctionDef) and not node.decorator_list and u.param_sig:
                    self.funcs[u.qualname] = u
            for st in u.stmts:
                if isinstance(st, (ir.IRClassDef, ir.IRFuncDef)):
                    self.definition[st.child_scope_id] = (u, st)
        count["classes"] = len(self.classes)
        count["functions"] = len(self.funcs)

    def node(self, u):
        if u.kind is ir.ScopeKind.CLASS:
            return self.w.lens.classes[u.qualname]
        if u.kind is ir.ScopeKind.MODULE:
            return self.w.lens.modules[u.module_qualname]
        return self.w.lens.defs[u.qualname].node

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

    def operand(self, u, raw, n):
        if isinstance(n, ast.Name):
            return self.operand_name(u, raw, n.id)
        if isinstance(n, ast.Constant):
            st = self.one(u, raw)
            return (
                isinstance(st, ir.IRAssignConst)
                and type(st.lit_val) is type(n.value)
                and st.lit_val == n.value
                and _span(st) == _span(n)
            )
        if isinstance(n, ast.Attribute):
            st = self.at(u, n, ir.IRLoadAttr)
            if not st or st.attr_name != n.attr or not self.operand_name(u, raw, st.target):
                return False
            return not isinstance(n.value, ast.Name) or self.operand_name(u, st.base_var, n.value.id)
        if isinstance(n, ast.Call):
            st = self.at(u, n, ir.IRCallStmt)
            return bool(st and st.target and self.operand_name(u, raw, st.target))
        if isinstance(n, (ast.Tuple, ast.Dict, ast.List)):
            st = self.at(u, n, ir.IRAllocObj)
            return bool(
                st and st.alloc_kind == type(n).__name__.lower() and self.operand_name(u, raw, st.target)
            )
        return True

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
            if not self.operand(u, raw[0], arg):
                return None
        for syntax, raw in zip(n.keywords, st.kw_args, strict=True):
            if not self.operand(u, raw[1], syntax.value):
                return None
        return st

    def binding(self, u, key):
        return self.w.binding.get((u.scope_id, key), ())

    def builtin(self, u, key):
        mod = self.modules.get(norm(u.module_qualname))
        return bool(
            mod
            and not self.stars[mod.module_qualname]
            and key not in u.local_vars | u.free_vars
            and not self.binding(mod, key)
        )

    def _star(self, mod, key):
        """Permit one source wildcard only with an explicit, constant export tuple."""
        stars = self.stars[mod.module_qualname]
        if len(stars) != 1 or self.binding(mod, key):
            return None
        st = stars[0]
        if st.relative_level or not st.module_qualname:
            return None
        target = self.modules.get(norm(st.module_qualname))
        if not target or self.stars[target.module_qualname]:
            return None
        if target.module_qualname not in self._exports:
            sn = self.one(target, "__all__")
            names = set()
            if isinstance(sn, ir.IRAllocObj) and sn.alloc_kind == "tuple":
                for n in self.node(target).body:
                    if not (
                        isinstance(n, ast.Assign)
                        and len(n.targets) == 1
                        and isinstance(n.targets[0], ast.Name)
                        and n.targets[0].id == "__all__"
                        and isinstance(n.value, ast.Tuple)
                        and _span(n.value) == _span(sn)
                    ):
                        continue
                    if len(n.value.elts) != len(sn.elem_vars):
                        continue
                    for item, raw in zip(n.value.elts, sn.elem_vars, strict=True):
                        c = self.one(target, raw)
                        if not (
                            isinstance(item, ast.Constant)
                            and type(item.value) is str
                            and isinstance(c, ir.IRAssignConst)
                            and c.lit_val == item.value
                            and _span(c) == _span(item)
                        ):
                            names.clear()
                            break
                        names.add(item.value)
            self._exports[target.module_qualname] = (sn, names)
        sn, names = self._exports[target.module_qualname]
        if key not in names:
            return None
        p = (
            Proof()
            .at(st, "star-import", target.module_qualname, "import-executed")
            .at(sn, "export-tuple", key)
        )
        return target, p

    def _class_ref(self, mod, key, depth=0):
        if depth > 5:
            return None
        proof = Proof()
        if self.stars[mod.module_qualname]:
            result = self._star(mod, key)
            if not result:
                return None
            mod, proof = result
        st = self.one(mod, key)
        if isinstance(st, ir.IRClassDef):
            unit = self.w.units.get(st.child_scope_id)
            if not unit or unit.qualname not in self.classes or st.decorator_vars:
                return None
            if self.w.definitions.get(unit.qualname) != (mod, st):
                return None
            return unit.qualname, proof.at(st, "class", unit.qualname)
        if not isinstance(st, ir.IRImportStmt) or not st.imported_symbol:
            return None
        address = self.w.lens.imports.get(mod.module_qualname, {}).get(key, "")
        owner, _, local = address.rpartition(".")
        if local != st.imported_symbol or not owner:
            return None
        if st.relative_level == 0 and norm(owner) != norm(st.module_qualname):
            return None
        target = self.modules.get(norm(owner))
        if not target or target is mod:
            return None
        ans = self._class_ref(target, local, depth + 1)
        if not ans:
            return None
        name, p = ans
        return name, proof.at(st, "import", address, "import-executed").add(p)

    def reference(self, u, n):
        if not isinstance(n, (ast.Name, ast.Attribute)):
            return None
        base = n if isinstance(n, ast.Name) else n.value
        if not isinstance(base, ast.Name):
            return None
        if u.kind is not ir.ScopeKind.MODULE and base.id in (u.local_vars | u.free_vars):
            return None
        mod = self.modules.get(norm(u.module_qualname))
        if not mod:
            return None
        if isinstance(n, ast.Name):
            return self._class_ref(mod, n.id)
        st = self.one(mod, base.id)
        if self.stars[mod.module_qualname] or not isinstance(st, ir.IRImportStmt):
            return None
        addr = self.w.lens.imports.get(mod.module_qualname, {}).get(base.id, "")
        if not addr or st.imported_symbol and st.imported_symbol != addr.rsplit(".", 1)[-1]:
            return None
        expected = (
            st.module_qualname + "." + st.imported_symbol if st.imported_symbol else st.module_qualname
        )
        if st.relative_level == 0 and norm(expected) != norm(addr):
            return None
        target = self.modules.get(norm(addr))
        if not target:
            return None
        result = self._class_ref(target, n.attr)
        if not result:
            return None
        cls, proof = result
        return cls, Proof().at(st, "module-import", addr, "import-executed").add(proof)

    def order(self, c, stack=()):
        if c in self.orders:
            return self.orders[c]
        if c in stack or len(stack) > 24 or c not in self.classes:
            return (), Proof()
        u = self.classes[c]
        parent, st = self.w.definitions[c]
        n = self.node(u)
        if (
            parent.module_qualname in self.w.tainted
            or self.one(parent, st.target_var) is not st
            or st.decorator_vars
            or n.decorator_list
            or n.keywords
            or len(st.base_vars) != len(n.bases)
        ):
            return (), Proof()
        bases = []
        lines = []
        p = Proof().at(st, "class", c)
        for x, raw in zip(n.bases, st.base_vars, strict=True):
            if isinstance(x, ast.Name) and x.id == "object" and self.builtin(parent, "object"):
                continue
            if isinstance(x, ast.Name) and not self.operand_name(parent, raw, x.id):
                return (), Proof()
            ref = self.reference(parent, x)
            if not ref:
                return (), Proof()
            name, link = ref
            line, proof = self.order(name, (*stack, c))
            if not line:
                return (), Proof()
            bases.append(name)
            lines.append(line)
            p = p.add(link, proof)
        linear = _c3(bases, lines)
        if bases and not linear:
            return (), Proof()
        order = (c, *linear)
        if tuple(self.w.order(c)) != order or not self.w.lineage_ok(c):
            p = p.add(gap="conditional-mro")
        self.orders[c] = (order, p)
        return order, p

    def owner(self, c, key, after=None):
        seq, _ = self.order(c)
        if after:
            if after not in seq:
                return None
            seq = seq[seq.index(after) + 1 :]
        return next((o for o in seq if key in self.w.index.writes.get(o, ())), None)

    def method(self, c, key, after=None):
        cache = c, key, after
        if cache in self._attrs:
            return self._attrs[cache]
        home = self.owner(c, key, after)
        self._attrs[cache] = None
        if not home:
            return None
        member = self.w.member(home, key)
        if not member or member.binding != "method":
            return None
        u = member.scope
        if self.funcs.get(u.qualname) is not u or self.w.lens.defs[u.qualname].owner != home:
            return None
        if not first(u) or not self.definition.get(u.scope_id):
            return None
        parent, decl = self.definition[u.scope_id]
        if parent is not self.classes[home] or self.one(parent, key) is not decl or decl.decorator_vars:
            return None
        if self.binding(u, first(u)):
            return None
        self._attrs[cache] = u
        return u

    def methods(self, c):
        if c not in self._entry_cache:
            self._entry_cache[c] = tuple(self._methods(c))
        return self._entry_cache[c]

    def _methods(self, c):
        for home in self.order(c)[0]:
            for n in self.node(self.classes[home]).body:
                if isinstance(n, ast.FunctionDef):
                    u = self.method(c, n.name)
                    if u and self.w.lens.defs[u.qualname].owner == home:
                        yield u

    def ordinary(self, c):
        seq, _ = self.order(c)
        return bool(
            seq
            and not any(
                self.owner(c, k) for k in ("__getattribute__", "__setattr__", "__get__", "__set__")
            )
        )

    def blocked_fields(self):
        if not self.assignments:
            return
        names = {key for _, key in self.assignments}
        for unit in (*self.modules.values(), *self.funcs.values()):
            for st in unit.stmts:
                if isinstance(st, ir.IRStoreAttr) and st.attr_name in names:
                    base, key = st.base_var, st.attr_name
                elif (
                    isinstance(st, ir.IRCallStmt)
                    and st.func_var in ("setattr", "delattr")
                    and self.builtin(unit, st.func_var)
                    and len(st.pos_args) >= 2
                ):
                    raw = self.one(unit, st.pos_args[1][0])
                    if (
                        not isinstance(raw, ir.IRAssignConst)
                        or type(raw.lit_val) is not str
                        or raw.lit_val not in names
                    ):
                        continue
                    base, key = st.pos_args[0][0], raw.lit_val
                else:
                    continue
                for _ in range(4):
                    copy = self.one(unit, base)
                    if not isinstance(copy, ir.IRCopyVar):
                        break
                    base = copy.source
                ref = self.reference(unit, ast.Name(id=base, ctx=ast.Load()))
                if ref:
                    self.replaced.add((ref[0], key))

    def free_function(self, u, node):
        """Only unshadowed functions defined directly at module scope."""
        if not isinstance(node, ast.Name) or node.id in u.local_vars | u.free_vars:
            return None
        mod = self.modules.get(norm(u.module_qualname))
        if not mod or self.stars[mod.module_qualname]:
            return None
        st = self.one(mod, node.id)
        p = Proof()
        if isinstance(st, ir.IRImportStmt) and st.imported_symbol:
            addr = self.w.lens.imports.get(mod.module_qualname, {}).get(node.id, "")
            pkg, _, key = addr.rpartition(".")
            mod = self.modules.get(norm(pkg))
            if not mod or key != st.imported_symbol or self.stars[mod.module_qualname]:
                return None
            p = p.at(st, "import", addr, "import-executed")
            st = self.one(mod, key)
        if not isinstance(st, ir.IRFuncDef) or st.decorator_vars:
            return None
        target = self.w.units.get(st.child_scope_id)
        if (
            not target
            or self.funcs.get(target.qualname) is not target
            or self.w.lens.defs[target.qualname].owner
        ):
            return None
        return target, p.at(st, "function", target.qualname)

    def declarations(self):
        for c, u in sorted(self.classes.items()):
            for n in self.node(u).body:
                if not (
                    isinstance(n, ast.Assign)
                    and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Name)
                    and isinstance(n.value, ast.Call)
                ):
                    continue
                key = n.targets[0].id
                self.count["field_calls"] += 1
                site = self.call(u, n.value)
                if not site or self.one(u, key) is not site or site.target != key:
                    continue
                result = self.reference(u, n.value.func)
                if not result:
                    self.count["unresolved_constructor"] += 1
                    continue
                cls, proof = result
                if (
                    not self.ordinary(cls)
                    or self.owner(cls, "__new__")
                    or not self.method(cls, "__call__")
                ):
                    continue
                if not self.ordinary(c):
                    continue
                p = proof.add(self.order(cls)[1], self.order(c)[1]).at(
                    site, "class-field", c + "." + key, "declaration-live"
                )
                self.assignments[c, key] = Root(c, c, key, cls, n.value, site, p)
                self.count["declarations"] += 1
        if not self.assignments:
            return
        self.blocked_fields()
        for c in sorted(self.classes):
            if not self.ordinary(c):
                continue
            for parent in self.order(c)[0]:
                for (declared, key), root in sorted(self.assignments.items()):
                    if declared != parent or self.owner(c, key) != declared:
                        continue
                    if any((base, key) in self.replaced for base in self.order(c)[0]):
                        self.count["replaced_class_field"] += 1
                        continue
                    if self.count["roots"] >= self.limits.roots:
                        self.count["root_limit"] += 1
                        return
                    self.count["roots"] += 1
                    yield root._replace(owner=c, proof=root.proof.add(self.order(c)[1]))

    def store(self, u, target):
        if not isinstance(target, ast.Attribute) or not isinstance(target.value, ast.Name):
            return None
        return self.at(
            u,
            target,
            ir.IRStoreAttr,
            test=lambda s: (
                s.attr_name == target.attr and self.operand_name(u, s.base_var, target.value.id)
            ),
        )

    def provider(self, u, formal, attr, store):
        """A carrier initializer stores a formal whose actual default is an allocation."""
        sig = u.param_sig
        raw = dict(sig.default_init_vars).get(formal)
        node = defaults(self.node(u)).get(formal)
        parent, decl = self.definition[u.scope_id]
        if not raw or not node or not self.operand_name(u, store.value_var, formal):
            return None
        value = self.one(parent, raw)
        p = Proof()
        if isinstance(node, ast.Name) and isinstance(value, ir.IRCopyVar) and value.source == node.id:
            if self.binding(parent, node.id):
                return None
            p = p.at(value, "default-load", node.id)
            unit = self.modules.get(norm(u.module_qualname))
            if not unit:
                return None
            site = self.one(unit, node.id)
            if not isinstance(site, ir.IRCallStmt) or _span(site) >= _span(decl):
                return None
            found = [
                n.value
                for n in self.node(unit).body
                if isinstance(n, ast.Assign)
                and len(n.targets) == 1
                and isinstance(n.targets[0], ast.Name)
                and n.targets[0].id == node.id
                and isinstance(n.value, ast.Call)
                and self.call(unit, n.value) is site
            ]
            if len(found) != 1:
                return None
            node = found[0]
        elif (
            isinstance(node, ast.Call)
            and isinstance(value, ir.IRCallStmt)
            and self.call(parent, node) is value
        ):
            unit, site = parent, value
        else:
            return None
        ref = self.reference(unit, node.func)
        if not ref:
            return None
        cls, source = ref
        if not self.ordinary(cls) or self.owner(cls, "__new__"):
            return None
        p = (
            source.add(self.order(cls)[1])
            .at(site, "default-constructor", cls)
            .add(p)
            .at(decl, "default-formal", formal)
        )
        return Provider(parent.qualname, attr, formal, store, u, unit, node, cls, p)

    def inventory(self, roots):
        if not roots:
            return
        owners = {x.owner for x in roots}
        keys = {x.key for x in roots}
        for q, u in sorted(self.funcs.items()):
            node = self.node(u)
            owner = self.w.lens.defs[q].owner
            if owner and node.name == "__init__" and self.method(owner, "__init__") is u:
                for n in node.body:
                    if not (
                        isinstance(n, ast.Assign)
                        and len(n.targets) == 1
                        and isinstance(n.value, ast.Name)
                    ):
                        continue
                    st = self.store(u, n.targets[0])
                    if not st or st.base_var != first(u) or n.value.id not in params(u):
                        continue
                    if self.binding(u, n.value.id):
                        continue
                    if (
                        sum(
                            isinstance(t, ir.IRStoreAttr)
                            and t.base_var == first(u)
                            and t.attr_name == st.attr_name
                            for t in u.stmts
                        )
                        != 1
                    ):
                        continue
                    provider = self.provider(u, n.value.id, st.attr_name, st)
                    if provider:
                        self.providers[st.attr_name].append(provider)
                        self.count["providers"] += 1
            seen = set()
            for n in members(node):
                if not isinstance(n, ast.Call):
                    continue
                if (
                    isinstance(n.func, ast.Attribute)
                    and isinstance(n.func.value, ast.Name)
                    and n.func.attr in keys
                ):
                    key = n.func.attr
                    name = n.func.value.id
                    if (
                        name in params(u)
                        and not (owner and name == first(u))
                        and not self.binding(u, name)
                    ):
                        args = [*n.args, *(z.value for z in n.keywords)]
                        if (
                            any(isinstance(a, ast.Name) and a.id == name for a in args)
                            and (key, name) not in seen
                        ):
                            seen.add((key, name))
                            self.protocols[key].append((u, name))
                if not isinstance(n.func, (ast.Name, ast.Attribute)):
                    continue
                ref = self.reference(u, n.func)
                if ref and ref[0] in owners and ref[0] not in seen and self.call(u, n):
                    self.locals[ref[0]].append(u)
                    seen.add(ref[0])

    def carrier_choices(self, c):
        """Find only lexical reads that transport an actual stored provider field."""
        for home in self.order(c)[0]:
            u = self.method(home, "__init__")
            if not u or self.w.lens.defs[u.qualname].owner != home:
                continue
            for n in members(self.node(u)):
                if not isinstance(n, ast.Assign) or len(n.targets) != 1:
                    continue
                target = n.targets[0]
                if not (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == first(u)
                ):
                    continue
                value = n.value
                if not isinstance(value, ast.Attribute) or not isinstance(value.value, ast.Name):
                    continue
                formal = value.value.id
                if formal not in params(u)[1:] or self.binding(u, formal):
                    continue
                store = self.store(u, target)
                load = self.at(
                    u,
                    value,
                    ir.IRLoadAttr,
                    test=lambda t: t.attr_name == value.attr and t.base_var == formal,
                )
                if not store or not load or not self.operand_name(u, store.value_var, load.target):
                    continue
                for p in self.providers.get(value.attr, ()):
                    yield formal, p, target.attr

    def starts(self, root):
        """Local owner construction, external owner method, then free parameter."""
        for u in self.locals.get(root.owner, ()):
            yield Entry(0, u)
        if not self.limits.templates:
            return
        candidate = list(self.carrier_choices(root.owner))
        slots = {name for _, _, name in candidate}
        for u in self.methods(root.owner):
            node = self.node(u)
            if node.name in ("__init__", "__new__"):
                continue
            first_arg = first(u)
            aliases = {first_arg}
            for stmt in members(node):
                if (
                    isinstance(stmt, ast.Assign)
                    and isinstance(stmt.value, ast.Name)
                    and stmt.value.id in aliases
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                ):
                    aliases.add(stmt.targets[0].id)
            relevant = any(
                isinstance(n, ast.Attribute)
                and isinstance(n.value, ast.Name)
                and n.value.id in aliases
                and n.attr == root.key
                and isinstance(n.ctx, ast.Load)
                for n in members(node)
            )
            for n in members(node):
                if not isinstance(n, ast.Call):
                    continue
                fn = n.func
                if isinstance(fn, ast.Name) and any(
                    isinstance(a, ast.Name) and a.id in aliases for a in n.args
                ):
                    free = self.free_function(u, fn)
                    if free and any(v is free[0] for v, _ in self.protocols.get(root.key, ())):
                        relevant = True
                if isinstance(fn, ast.Name) and fn.id == first_arg:
                    relevant = True
                if (
                    isinstance(fn, ast.Attribute)
                    and isinstance(fn.value, ast.Name)
                    and fn.value.id == first_arg
                    and fn.attr == root.key
                ):
                    relevant = True
                if (
                    isinstance(fn, ast.Attribute)
                    and isinstance(fn.value, ast.Attribute)
                    and isinstance(fn.value.value, ast.Name)
                    and fn.value.value.id == first_arg
                ):
                    if (
                        fn.value.attr == root.key
                        or fn.value.attr in slots
                        or any(isinstance(a, ast.Name) and a.id == first_arg for a in n.args)
                    ):
                        relevant = True
                if any(
                    isinstance(a, ast.Attribute)
                    and isinstance(a.value, ast.Name)
                    and a.value.id == first_arg
                    and a.attr == root.key
                    for a in n.args
                ):
                    relevant = True
            if not relevant:
                continue
            yield Entry(1, u)
            for name, p, key in candidate:
                yield Entry(1, u, name, p, key)
        if self.limits.templates < 2:
            return
        for u, formal in self.protocols.get(root.key, ()):
            yield Entry(2, u, formal)
            for name, p, key in candidate:
                yield Entry(2, u, formal, p, name)


class Bind:
    """Native validation of each explicit call, default and packet forwarding."""

    def fail(self, kind):
        self.count[kind] += 1
        raise Reject

    def default(self, u, name, raw):
        parent, _ = self.index.definition[u.scope_id]
        st = self.index.one(parent, raw)
        value = defaults(self.index.node(u)).get(name)
        v = literal(value)
        if v.kind == "literal":
            if (
                not isinstance(st, ir.IRAssignConst)
                or type(st.lit_val) != type(v.data)
                or st.lit_val != v.data
            ):
                return UNKNOWN
        elif v.kind == "tuple":
            if (
                not isinstance(st, ir.IRAllocObj)
                or st.alloc_kind != "tuple"
                or len(st.elem_vars) != len(v.data)
            ):
                return UNKNOWN
        else:
            return UNKNOWN
        return v.at(st, "default", name)

    def bind(self, u, recv, a, site, p, *, operation="bind", extra=None):
        if not u or not u.param_sig or not self.index.definition.get(u.scope_id):
            self.fail("missing_signature")
        s = u.param_sig
        markers = OperandLinks()
        mark = markers.mark

        pos = []
        keys = []
        p = p.add(a.proof)
        for v in a.pos:
            if v.kind == "star":
                pos.append(StarredArgument(tuple(mark(x) for x in v.data)))
            else:
                pos.append(mark(v))
        for key, v in a.kw:
            if key is None:
                if (
                    v.kind != "mapping"
                    or not v.data.usable
                    or any(type(k) is not str for k in v.data.items)
                ):
                    self.fail("unresolved_arity")
                p = p.add(v, v.data.proof)
                keys.append(KeywordExpansion(tuple((k, mark(x)) for k, x in v.data.items.items())))
            else:
                keys.append((key, mark(v)))
        if len(markers) > self.lim.arity:
            self.fail("arity_limit")
        dv = {
            raw: mark(extra[name] if extra and name in extra else self.default(u, name, raw))
            for name, raw in s.default_init_vars
        }
        receiver = mark(recv) if recv is not None else None
        self.count["native_binds"] += 1
        answer = self.index.binder.bind_call_arguments(
            s, CallArguments(tuple(pos), tuple(keys)), dv, bound_self=receiver
        )
        if not isinstance(answer, BindingPlan):
            self.count["failed_binds"] += 1
            if isinstance(answer, CallBindingError):
                self.count["binding_" + answer.kind.value] += 1
                if "existential-arguments" in p.gaps:
                    self.count["open_conflict_rejected"] += 1
                self.fail("rejected_arity")
            self.fail("unresolved_arity")
        self.count["native_success"] += 1
        if operation in ("entry-shape", "carrier-shape", "initializer-template"):
            keys = tuple(k for k, _ in a.kw if k is not None)
            p = p.at(site, "template-packet", "pos=" + str(len(pos)) + ",keys=" + ",".join(keys))
        env = dict(markers.named(answer.named))
        if answer.varargs:
            k, items = answer.varargs
            env[k] = Value("tuple", markers.positional(items), p)
        if answer.kwargs:
            k, items = answer.kwargs
            env[k] = mapping(markers.named(items), p)
        return env, p.at(site, operation, u.qualname)

    def hypothetical(self, u, overrides=(), packet=None):
        """A single accepted external template, separate from explicit operands."""
        values = dict(overrides)
        s = u.param_sig
        default = dict(s.default_init_vars)
        pos = []
        kw = []
        formals = (*s.posonly_params, *s.pos_or_kw_params)
        omit = int(bool(self.w.lens.defs[u.qualname].owner))
        needed = 0
        for i, k in enumerate(formals[omit:]):
            if k not in default or (k in s.posonly_params and k in values):
                needed = i + 1
        if packet and packet.positional:
            needed = len(formals) - omit
        for i, k in enumerate(formals[omit:]):
            if i < needed:
                pos.append(values.pop(k, UNKNOWN))
        for k in s.kwonly_params:
            if k not in default and k not in values:
                values[k] = UNKNOWN
        kw.extend(values.items())
        p = Proof()
        if packet is not None:
            _, site = self.index.definition[u.scope_id]
            if packet.positional is not None:
                if not s.vararg_name:
                    self.fail("missing_varargs")
                pos.extend((UNKNOWN,) * packet.positional)
                p = p.at(site, "positional-witness", packet.positional, "existential-arguments").add(
                    gap="open-positional"
                )
            if packet.keys is not None:
                if not s.kwarg_name or set(packet.keys) & set(
                    (*s.pos_or_kw_params, *s.kwonly_params, *values)
                ):
                    self.fail("excluded_key")
                kw.extend((k, UNKNOWN) for k in packet.keys)
                p = p.at(
                    site, "keyword-witness", "{" + ",".join(packet.keys) + "}", "existential-arguments"
                ).add(gap="open-keywords")
        return Args(tuple(pos), tuple(kw), p)


class Activation(Bind):
    """Link an external owner to a real carrier and keep initial overrides explicit."""

    def guarded_new(self, cls, recv, args, site, p, template):
        home = self.index.owner(cls, "__new__")
        if not home:
            return p
        self.count["custom_new"] += 1
        owner = self.index.classes[home]
        decl = self.index.one(owner, "__new__")
        if (
            not isinstance(decl, ir.IRFuncDef)
            or decl.decorator_vars
            or self.index.owner(cls, "__new__", home)
        ):
            self.fail("new_unsupported")
        u = self.w.units.get(decl.child_scope_id)
        if not u or self.index.funcs.get(u.qualname) is not u or not self.index.builtin(u, "super"):
            self.fail("new_unsupported")
        first_name = first(u)
        if not first_name or self.index.binding(u, first_name) or "__class__" not in u.free_vars:
            self.fail("new_unsupported")
        env, p = self.bind(
            u,
            recv,
            args,
            decl if template else site,
            p,
            operation="new-template" if template else "new-bind",
        )
        body = [
            x
            for x in self.index.node(u).body
            if not (isinstance(x, ast.Expr) and isinstance(x.value, ast.Constant))
        ]
        if len(body) != 1 or not isinstance(body[0], ast.If):
            self.fail("new_unsupported")
        check = body[0]
        t = check.test
        if not (
            isinstance(t, ast.Compare)
            and len(t.ops) == 1
            and isinstance(t.ops[0], (ast.In, ast.NotIn))
            and isinstance(t.left, ast.Constant)
            and type(t.left.value) is str
            and isinstance(t.comparators[0], ast.Name)
            and t.comparators[0].id == u.param_sig.kwarg_name
        ):
            self.fail("new_unsupported")
        marker = self.index.at(u, t.left, ir.IRAssignConst)
        comparison = self.index.at(u, t, ir_ops.IRBinOp)
        expected = ir_ops.BinOpKind.IN if isinstance(t.ops[0], ast.In) else ir_ops.BinOpKind.NOT_IN
        if (
            not marker
            or marker.lit_val != t.left.value
            or not comparison
            or comparison.op is not expected
            or comparison.left_var != marker.target
            or comparison.right_var != u.param_sig.kwarg_name
        ):
            self.fail("unlinked_new_guard")
        jump = self.index.at(u, check, ir.IRJumpCond, test=lambda x: x.cond_var == comparison.target)
        if not jump:
            self.fail("unlinked_new_guard")
        p = p.at(marker, "new-key", marker.lit_val).at(comparison, "new-condition", expected.value)
        mapping_value = env.get(u.param_sig.kwarg_name)
        if not mapping_value or mapping_value.kind != "mapping":
            self.fail("new_unsupported")
        positive = (t.left.value in mapping_value.data.items) != isinstance(t.ops[0], ast.NotIn)
        chosen = check.body if positive else check.orelse
        if len(chosen) != 1 or not isinstance(chosen[0], ast.Return):
            self.fail("new_other_result")
        call = chosen[0].value
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "__new__"
            and len(call.args) == 1
            and isinstance(call.args[0], ast.Name)
            and call.args[0].id == first_name
            and not call.keywords
        ):
            self.fail("new_other_result")
        inner = call.func.value
        if not (
            isinstance(inner, ast.Call)
            and isinstance(inner.func, ast.Name)
            and inner.func.id == "super"
            and not inner.args
            and not inner.keywords
        ):
            self.fail("new_unsupported")
        outer = self.index.call(u, call)
        before = self.index.call(u, inner)
        load = self.index.at(u, call.func, ir.IRLoadAttr)
        if (
            not outer
            or not before
            or not load
            or not self.index.operand_name(u, load.base_var, before.target)
        ):
            self.fail("new_unsupported")
        return p.at(before, "new-super", home).at(
            outer, "guarded-new", t.left.value, "allocation-completes"
        )

    def template_args(self, cls, init, entry, carrier):
        if not init:
            return Args()
        kw = {}
        if carrier is not None:
            name = entry.formal if entry.tier == 1 else entry.slot
            kw[name] = carrier
        # A default None used as an operand may need an external value on a
        # viable path. Supply it through the same checked initializer sequence.
        for home in self.index.order(cls)[0]:
            unit = self.index.method(home, "__init__")
            if not unit or self.w.lens.defs[unit.qualname].owner != home:
                continue
            node = self.index.node(unit)
            dv = defaults(node)
            for x in members(node):
                if not isinstance(x, ast.BinOp):
                    continue
                for side in (x.left, x.right):
                    if not isinstance(side, ast.Name) or side.id in kw:
                        continue
                    default = dv.get(side.id)
                    if (
                        isinstance(default, ast.Constant)
                        and default.value is None
                        and not self.index.binding(unit, side.id)
                    ):
                        kw[side.id] = UNKNOWN
        return self.hypothetical(init, kw.items())

    def instance(self, cls, kind, args, p, site, *, template=False):
        if not self.index.ordinary(cls):
            self.fail("nonordinary")
        if kind not in ("owner", "element") and self.index.owner(cls, "__new__"):
            self.fail("new_unsupported")
        p = p.add(self.index.order(cls)[1])
        self.serial += 1
        v = Value(
            "object",
            Obj(
                cls,
                "owner" if kind == "element" else kind,
                token=self.serial,
                transferred=kind == "element",
            ),
            p,
        )
        if kind == "owner":
            v.data.fields[self.root.key] = self.handler
        init = self.index.method(cls, "__init__")
        p = self.guarded_new(cls, v, args, site, p, template)
        if not init:
            if self.index.owner(cls, "__init__") or args.pos or args.kw:
                self.fail("object_arity")
            p = p.at(site, "object-default", cls)
        else:
            decl = self.index.definition[init.scope_id][1]
            env, p = self.bind(
                init,
                v,
                args,
                decl if template else site,
                p,
                operation="initializer-template" if template else "bind",
            )
            frame = Frame(init, env, p, "initialize")
            if cls in self.creating:
                self.fail("recursive_constructor")
            self.creating.add(cls)
            try:
                self.initialize(frame, v)
            finally:
                self.creating.remove(cls)
            p = frame.proof
        if kind == "owner":
            current = v.data.fields.get(self.root.key)
            if role(current) != "handler" or current.data is not self.handler.data:
                self.fail("overridden_field")
        return replace(v, proof=p.add(gap="initialization-completes"))

    def initialize(self, f, recv):
        if f.depth >= self.lim.depth:
            self.fail("depth_limit")
        self.count["initializer_frames"] += 1
        u = f.unit
        if u.scope_id in f.active:
            self.fail("recursive_initializer")
        f.active = (*f.active, u.scope_id)
        if self.index.binding(u, first(u)):
            self.fail("changed_receiver")
        f.env[first(u)] = recv
        self.init_block(f, recv, self.index.node(u).body)

    def init_block(self, f, recv, body):
        for n in body:
            self.tick()
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                if n.value is None:
                    continue
                if len(targets) != 1:
                    if any(isinstance(t, ast.Attribute) for t in targets):
                        self.fail("initializer_store")
                    continue
                t = targets[0]
                if isinstance(t, ast.Name):
                    f.env[t.id] = self.simple(f, n.value)
                elif (
                    isinstance(t, ast.Attribute)
                    and isinstance(t.value, ast.Name)
                    and t.value.id == first(f.unit)
                ):
                    st = self.index.store(f.unit, t)
                    if not st:
                        self.fail("initializer_store")
                    if isinstance(n.value, ast.Name) and not self.index.operand_name(
                        f.unit, st.value_var, n.value.id
                    ):
                        self.fail("initializer_store")
                    if isinstance(n.value, ast.Attribute):
                        load = self.index.at(f.unit, n.value, ir.IRLoadAttr)
                        if not load or not self.index.operand_name(f.unit, st.value_var, load.target):
                            self.fail("initializer_store")
                    x = self.simple(f, n.value)
                    recv.data.fields[t.attr] = x.via(f.proof).at(st, "instance-store", t.attr)
                    if role(x) or t.attr == self.root.key:
                        f.proof = f.proof.add(x).at(st, "instance-store", t.attr)
                continue
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
                call = n.value
                if isinstance(call.func, ast.Attribute) and call.func.attr == "__init__":
                    target = self.super_member(f, call.func, recv)
                    site = self.index.call(f.unit, call)
                    if not target or not site:
                        self.fail("unverified_super")
                    method, edge = target
                    args = self.operands(f, call, site)
                    env, p = self.bind(method, recv, args, site, f.proof.add(edge))
                    sub = Frame(method, env, p, "initialize", f.depth + 1, (), f.active)
                    self.initialize(sub, recv)
                    f.proof = sub.proof
                    continue
                if (
                    isinstance(call.func, ast.Name)
                    and call.func.id in ("setattr", "delattr")
                    and call.args
                    and isinstance(call.args[0], ast.Name)
                    and call.args[0].id == first(f.unit)
                ):
                    self.fail("dynamic_write")
                if isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name):
                    base = f.env.get(call.func.value.id, UNKNOWN)
                    if base.kind == "mapping":
                        base.data.usable = False
                continue
            if isinstance(n, ast.If):
                condition = self.condition(f, n.test)
                if condition is None:
                    f.proof = f.proof.add(gap="initializer-branch")
                    condition = False
                if self.init_block(f, recv, n.body if condition else n.orelse):
                    return True
            elif isinstance(n, ast.Raise):
                self.fail("raised_initializer")
            elif isinstance(n, ast.Return):
                if n.value is not None and not (
                    isinstance(n.value, ast.Constant) and n.value.value is None
                ):
                    self.fail("nonempty_initializer_result")
                return True
            elif isinstance(
                n, (ast.For, ast.While, ast.Try, ast.With, ast.Match, ast.Delete, ast.AugAssign)
            ):
                if any(
                    isinstance(x, ast.Attribute)
                    and isinstance(x.ctx, (ast.Store, ast.Del))
                    and isinstance(x.value, ast.Name)
                    and x.value.id == first(f.unit)
                    for x in ast.walk(n)
                ):
                    self.fail("unresolved_initializer_effect")
                f.proof = f.proof.add(gap="other-initializer-effects")
        return False

    def simple(self, f, n):
        if isinstance(n, ast.Call):
            result = self.index.reference(f.unit, n.func)
            site = self.index.call(f.unit, n)
            if result and site and not self.index.owner(result[0], "__new__"):
                cls, p = result
                # Only follow stored, ordinary collaborators. Unrelated
                # constructor calls are not needed to establish this path.
                if cls not in self.managers:
                    return UNKNOWN
                return self.instance(
                    cls,
                    "manager",
                    self.operands(f, n, site),
                    p.at(site, "manager-constructor", cls),
                    site,
                )
            return UNKNOWN
        if isinstance(n, (ast.Constant, ast.Name, ast.Attribute, ast.Tuple, ast.Dict)):
            return self.expression(f, n)
        return UNKNOWN

    def provider(self, item):
        owner = self.index.classes[item.carrier]
        if not self.index.ordinary(item.carrier) or self.index.owner(item.carrier, "__new__"):
            self.fail("unverified_carrier")
        f = Frame(item.unit, {}, Proof(), "declaration")
        site = self.index.call(item.unit, item.call)
        if not site:
            self.fail("unverified_provider")
        args = self.operands(f, item.call, site)
        value = self.instance(item.cls, "manager", args, item.proof, site)
        parent, decl = self.index.definition[item.init.scope_id]
        if parent is not owner:
            self.fail("carrier_owner")
        p = value.proof.add(self.index.order(item.carrier)[1]).at(
            decl, "carrier-template", item.carrier, "external-carrier"
        )
        carrier = Value("object", Obj(item.carrier, "carrier"), p)
        env, p = self.bind(
            item.init,
            carrier,
            self.hypothetical(item.init),
            decl,
            p,
            operation="carrier-shape",
            extra={item.param: value},
        )
        if env.get(item.param) is not value:
            self.fail("provider_consumed")
        p = p.at(item.store, "carrier-store", item.attr, "carrier-initialized")
        carrier.data.fields[item.attr] = value.via(p)
        return replace(carrier, proof=p)


class Expressions(Activation):
    """Sparse source evaluation. Unknown values never become receiver identities."""

    def tick(self):
        self.operations += 1
        if self.operations > self.lim.operations:
            self.fail("operation_limit")

    def super_member(self, f, node, recv):
        inner = node.value
        if not (
            isinstance(inner, ast.Call)
            and isinstance(inner.func, ast.Name)
            and inner.func.id == "super"
            and not inner.args
            and not inner.keywords
            and self.index.builtin(f.unit, "super")
        ):
            return None
        fn = self.w.lens.defs.get(f.unit.qualname)
        if not fn or not fn.owner or not role(recv):
            return None
        if self.index.binding(f.unit, first(f.unit)) or f.env.get(first(f.unit)) is not recv:
            return None
        if self.index.binding(f.unit, "__class__") or "__class__" not in f.unit.free_vars:
            return None
        site = self.index.call(f.unit, inner)
        load = self.index.at(f.unit, node, ir.IRLoadAttr)
        if (
            not site
            or not load
            or load.attr_name != node.attr
            or not self.index.operand_name(f.unit, load.base_var, site.target)
        ):
            return None
        method = self.index.method(recv.data.cls, node.attr, fn.owner)
        if not method:
            return None
        return method, Proof().at(site, "lexical-super", fn.owner).at(load, "parent-member", node.attr)

    def condition(self, f, n):
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            x = self.condition(f, n.operand)
            return None if x is None else not x
        if isinstance(n, ast.BoolOp):
            decisive = isinstance(n.op, ast.Or)
            for part in n.values:
                val = self.condition(f, part)
                if val is None:
                    return None
                if val == decisive:
                    return val
            return not decisive
        evaluate = self.simple if f.stage == "initialize" else self.expression
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            x = evaluate(f, n.left)
            y = evaluate(f, n.comparators[0])
            if "unknown" in (x.kind, y.kind):
                return None
            op = n.ops[0]
            if isinstance(op, (ast.Is, ast.IsNot)) and (x.data is None or y.data is None):
                return (x.data is y.data) != isinstance(op, ast.IsNot)
            if isinstance(op, (ast.Eq, ast.NotEq)) and x.kind == y.kind == "literal":
                return (x.data == y.data) != isinstance(op, ast.NotEq)
            if (
                isinstance(op, (ast.In, ast.NotIn))
                and x.kind == "literal"
                and type(x.data) is str
                and y.kind == "mapping"
                and y.data.usable
            ):
                f.proof = f.proof.add(y, y.data.proof)
                return (x.data in y.data.items) != isinstance(op, ast.NotIn)
            return None
        v = evaluate(f, n)
        if v.kind in ("literal", "tuple"):
            return bool(v.data)
        if v.kind == "mapping" and v.data.usable:
            return bool(v.data.items)
        return None

    def get(self, f, v, key, site, *, fallback=None):
        if not role(v):
            return UNKNOWN
        if key in v.data.fields:
            x = v.data.fields[key]
            if role(x) == "handler":
                if role(v) != "owner":
                    return UNKNOWN
                if key != self.root.key and f.stage != "produce" and not v.data.transferred:
                    return UNKNOWN
                return (
                    replace(x, origin=v.data.token)
                    .via(v)
                    .at(site, "handler-load", key, "class-field-survives")
                )
            return x.via(v).at(site, "field-load", key)
        member = self.index.method(v.data.cls, key)
        if member:
            return Value(
                "bound", (v, key), v.proof.at(site, "capture", member.qualname, "method-lookup")
            )
        if (
            fallback is not None
            and not self.index.owner(v.data.cls, key)
            and not self.index.owner(v.data.cls, "__getattr__")
        ):
            return fallback.at(site, "fallback", key, "attribute-absent")
        return UNKNOWN

    def read(self, f, n):
        site = self.index.at(f.unit, n, ir.IRLoadAttr)
        if not site or site.attr_name != n.attr:
            return UNKNOWN
        if isinstance(n.value, ast.Name) and not self.index.operand_name(
            f.unit, site.base_var, n.value.id
        ):
            self.fail("wrong_operand")
        if (
            isinstance(n.value, ast.Call)
            and isinstance(n.value.func, ast.Name)
            and n.value.func.id == "super"
        ):
            recv = f.env.get(first(f.unit), UNKNOWN)
            result = self.super_member(f, n, recv)
            if not result:
                self.fail("unverified_super")
            method, edge = result
            return Value("parent", (recv, method.qualname), recv.proof.add(edge))
        obj = self.expression(f, n.value)
        if obj.kind == "mapping":
            return Value("mapping-method", (obj, n.attr), obj.proof)
        if isinstance(n.value, ast.Attribute):
            before = self.index.at(f.unit, n.value, ir.IRLoadAttr)
            if not before or not self.index.operand_name(f.unit, site.base_var, before.target):
                self.fail("wrong_operand")
        return self.get(f, obj, n.attr, site)

    def operands(self, f, node, site):
        pos = []
        kw = []
        p = Proof()
        for n in node.args:
            if isinstance(n, ast.Starred):
                x = self.expression(f, n.value)
                if x.kind != "tuple":
                    self.fail("unresolved_arity")
                p = p.add(x).at(site, "tuple-expansion", len(x.data))
                pos.append(Value("star", x.data))
            else:
                v = self.expression(f, n)
                pos.append(v)
                if role(v) or v.kind in ("bound", "mapping"):
                    p = p.add(v)
        for item in node.keywords:
            value = self.expression(f, item.value)
            if item.arg is None:
                if value.kind != "mapping" or not value.data.usable:
                    self.fail("unresolved_arity")
                p = p.add(value, value.data.proof).at(
                    site, "mapping-expansion", "{" + ",".join(value.data.items) + "}"
                )
            elif role(value) or value.kind in ("bound", "mapping"):
                p = p.add(value)
            kw.append((item.arg, value))
        return Args(tuple(pos), tuple(kw), p)

    def projection(self, f, n):
        if len(n.generators) != 1:
            return UNKNOWN
        g = n.generators[0]
        if (
            g.is_async
            or not isinstance(g.iter, ast.Call)
            or not isinstance(g.iter.func, ast.Attribute)
            or g.iter.func.attr != "items"
            or g.iter.args
            or g.iter.keywords
        ):
            return UNKNOWN
        source = self.expression(f, g.iter.func.value)
        if source.kind != "mapping" or not source.data.usable:
            return UNKNOWN
        call = self.index.call(f.unit, g.iter)
        lowered = self.index.at(f.unit, n, ir.IRCallStmt, raw=True)
        if not call or not lowered or lowered.func_var != "$opaque_DictComp":
            return UNKNOWN
        p = source.proof.add(source.data.proof).at(call, "mapping-items", len(source.data.items))
        if not source.data.items:
            # With an actual empty mapping the key expression is never evaluated.
            return mapping(proof=p.at(lowered, "empty-projection", "0"))
        if not (
            isinstance(g.target, (ast.List, ast.Tuple))
            and len(g.target.elts) == 2
            and all(isinstance(t, ast.Name) for t in g.target.elts)
            and not g.ifs
            and isinstance(n.key, ast.Name)
            and isinstance(n.value, ast.Name)
            and n.key.id == g.target.elts[0].id
            and n.value.id == g.target.elts[1].id
        ):
            self.count["unsupported_projection"] += 1
            return UNKNOWN
        return mapping(
            source.data.items.items(), p.at(lowered, "identity-projection", len(source.data.items))
        )

    def expression(self, f, n):
        self.tick()
        if n is None:
            return NONE
        if isinstance(n, ast.Name):
            return f.env.get(n.id, UNKNOWN)
        if isinstance(n, ast.Constant):
            return literal(n)
        if isinstance(n, ast.Attribute):
            return self.read(f, n)
        if isinstance(n, ast.Call):
            return self.call(f, n)
        if isinstance(n, ast.Yield) and f.stage == "callback":
            st = self.index.at(f.unit, n, ir.IRYieldStmt)
            if st and not st.is_yield_from:
                return self.expression(f, n.value)
            return UNKNOWN
        if isinstance(n, ast.Tuple):
            if any(isinstance(x, ast.Starred) for x in n.elts):
                return UNKNOWN
            st = self.index.at(f.unit, n, ir.IRAllocObj)
            if not st or st.alloc_kind != "tuple" or len(st.elem_vars) != len(n.elts):
                return UNKNOWN
            return Value(
                "tuple",
                tuple(self.expression(f, x) for x in n.elts),
                Proof().at(st, "tuple", len(n.elts)),
            )
        if isinstance(n, ast.DictComp):
            return self.projection(f, n)
        if isinstance(n, ast.Dict):
            st = self.index.at(f.unit, n, ir.IRAllocObj)
            if not st or st.alloc_kind != "dict":
                return UNKNOWN
            result = mapping(proof=Proof().at(st, "dictionary", len(n.keys)))
            for k, v in zip(n.keys, n.values, strict=True):
                key = literal(k)
                if key.kind != "literal" or type(key.data) is not str:
                    return UNKNOWN
                result.data.items[key.data] = self.expression(f, v)
            return result
        if isinstance(n, ast.BoolOp):
            for x in n.values:
                v = self.expression(f, x)
                if v.kind == "literal":
                    yes = bool(v.data)
                elif v.kind == "mapping" and v.data.usable:
                    yes = bool(v.data.items)
                else:
                    return UNKNOWN
                if yes == isinstance(n.op, ast.Or):
                    return v
            return v
        if isinstance(n, ast.IfExp):
            ck = self.condition(f, n.test)
            return UNKNOWN if ck is None else self.expression(f, n.body if ck else n.orelse)
        if isinstance(n, ast.Subscript):
            v = self.expression(f, n.value)
            key = literal(n.slice)
            if v.kind == "mapping" and v.data.usable and key.kind == "literal" and type(key.data) is str:
                return v.data.items.get(key.data, UNKNOWN)
            return UNKNOWN
        if isinstance(
            n,
            (ast.BinOp, ast.JoinedStr, ast.FormattedValue, ast.List, ast.Set, ast.Compare, ast.UnaryOp),
        ):
            for x in ast.iter_child_nodes(n):
                if isinstance(x, ast.expr):
                    self.expression(f, x)
        return UNKNOWN

    def mapping_call(self, fn, args, site):
        v, key = fn.data
        m = v.data
        if not m.usable:
            return UNKNOWN
        if key in ("setdefault", "get") and not args.kw and len(args.pos) in (1, 2):
            name = args.pos[0]
            if name.kind == "literal" and type(name.data) is str:
                default = args.pos[1] if len(args.pos) == 2 else NONE
                if key == "get":
                    return m.items.get(name.data, default)
                m.proof = m.proof.at(site, "mapping-default", name.data)
                return m.items.setdefault(name.data, default)
        if key not in ("keys", "values", "items", "copy", "get"):
            m.usable = False
            self.count["mutated_packet"] += 1
        if key == "copy" and not args.pos and not args.kw:
            return mapping(m.items.items(), m.proof.at(site, "mapping-copy", "copy"))
        return UNKNOWN

    def dictionary(self, site, args):
        data = {}
        seen = set()
        if len(args.pos) > 1:
            return UNKNOWN
        p = args.proof
        if args.pos:
            x = args.pos[0]
            if x.kind != "mapping" or not x.data.usable:
                return UNKNOWN
            data.update(x.data.items)
            p = p.add(x, x.data.proof)
        for key, v in args.kw:
            pairs = v.data.items.items() if key is None else ((key, v),)
            for name, value in pairs:
                if name in seen:
                    self.fail("duplicate_dictionary_keyword")
                data[name] = value
                seen.add(name)
        return mapping(data.items(), p.at(site, "dictionary", len(data)))


class Flow(Expressions):
    """Follow only tracked operands. Method names alone cannot introduce an object."""

    def opaque(self, f, n):
        # Reach explicit nested callback expressions. An escaped dictionary
        # cannot support a later proof of a keyword expansion.
        for a in (*n.args, *(x.value for x in n.keywords if x.arg is not None)):
            v = self.expression(f, a.value if isinstance(a, ast.Starred) else a)
            if v.kind == "mapping":
                v.data.usable = False
                self.count["escaped_mapping"] += 1
        return UNKNOWN

    def call(self, f, n):
        site = self.index.call(f.unit, n)
        if not site:
            return UNKNOWN
        if isinstance(n.func, ast.Name):
            name = n.func.id
            if self.index.builtin(f.unit, name):
                if name in ("setattr", "delattr") and n.args and role(self.expression(f, n.args[0])):
                    self.fail("dynamic_write")
                if name == "getattr" and len(n.args) in (2, 3) and not n.keywords:
                    args = self.operands(f, n, site)
                    obj, k = args.pos[:2]
                    if k.kind == "literal" and type(k.data) is str:
                        val = args.pos[2] if len(args.pos) == 3 else None
                        return self.get(f, obj, k.data, site, fallback=val)
                    return UNKNOWN
                if name == "dict":
                    return self.dictionary(site, self.operands(f, n, site))
        if f.stage == "local":
            ref = self.index.reference(f.unit, n.func)
            if ref and (ref[0] == self.root.owner or ref[0] in self.managers):
                cls, proof = ref
                kind = "owner" if cls == self.root.owner else "manager"
                a = self.operands(f, n, site)
                p = f.proof.add(proof).at(site, "local-constructor", cls, "caller-active")
                return self.instance(cls, kind, a, p, site)
        if f.stage in ("entry", "local"):
            free = self.index.free_function(f.unit, n.func)
            if free:
                target, edge = free
                if any(u is target for u, _ in self.index.protocols.get(self.root.key, ())):
                    if f.depth >= self.lim.depth:
                        self.fail("depth_limit")
                    args = self.operands(f, n, site)
                    env, p = self.bind(target, None, args, site, f.proof.add(edge))
                    if not any(role(v) == "owner" for v in env.values()):
                        return UNKNOWN
                    bridges = (*f.bridges, (f.unit, site, target, "field_function"))
                    return self.execute(Frame(target, env, p, "manager", f.depth + 1, bridges, f.active))
        fn = self.expression(f, n.func)
        if fn.kind == "mapping-method":
            return self.mapping_call(fn, self.operands(f, n, site), site)
        if fn.kind == "parent":
            recv, q = fn.data
            target = self.index.funcs[q]
            key = self.index.node(target).name
        elif fn.kind == "bound":
            recv, key = fn.data
            target = self.index.method(recv.data.cls, key)
        elif role(fn) in ("owner", "handler", "manager"):
            recv = fn
            key = "__call__"
            target = self.index.method(recv.data.cls, key)
        else:
            return self.opaque(f, n)
        if not target:
            return UNKNOWN
        receiver = role(recv)
        if receiver not in ("owner", "handler", "manager"):
            return UNKNOWN
        if f.depth >= self.lim.depth:
            self.fail("depth_limit")
        args = self.operands(f, n, site)
        p = f.proof.add(fn, recv)
        if fn.kind == "bound" and isinstance(n.func, ast.Name):
            p = p.at(site, "invoke-capture", n.func.id)
        env, p = self.bind(target, recv, args, site, p)
        if first(target) not in env or env[first(target)] is not recv:
            self.fail("wrong_receiver")
        mode = None
        family = None
        staged = f.bridges
        token = f.token
        if receiver == "handler":
            if not recv.origin or (token and token != recv.origin):
                self.fail("wrong_owner")
            token = recv.origin
            if not any(s.operation == "handler-load" for s in p.path):
                self.fail("missing_load")
            if f.stage == "handler":
                if fn.kind == "parent":
                    family = "field_parent"
                elif any(role(x) == "owner" or x.kind == "bound" for x in env.values()):
                    family = "field_helper"
                else:
                    return UNKNOWN
            else:
                family = "field_callable" if key == "__call__" else "field_protocol"
                for outer, at, callee, tag in f.bridges:
                    self.emit(outer, at, callee, tag, p)
            self.emit(f.unit, site, target, family, p)
            mode = "handler"
            staged = ()
        elif receiver == "owner" and f.stage == "handler":
            if not token or token != recv.data.token:
                self.fail("wrong_callback_owner")
            family = (
                "field_capture"
                if fn.kind == "bound" and isinstance(n.func, ast.Name)
                else "field_callback"
            )
            self.emit(f.unit, site, target, family, p)
            if self.lim.callbacks and target.scope_id not in f.active:
                decl = self.index.definition[target.scope_id][1]
                if decl.is_generator and f.consuming != site.stmt_id:
                    return UNKNOWN
                if decl.is_generator:
                    p = p.at(site, "generator-call", target.qualname, "generator-consumed")
                child = Frame(
                    target,
                    fork(env),
                    p.add(gap="callback-entered"),
                    "callback",
                    f.depth + 1,
                    (),
                    f.active,
                    token,
                )
                try:
                    self.execute(child)
                except Reject:
                    self.count["refused_callback"] += 1
            return UNKNOWN
        elif receiver == "owner" and f.stage == "callback":
            if not token or token != recv.data.token or target.scope_id in f.active:
                return UNKNOWN
            if not (
                isinstance(n.func, ast.Attribute)
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == first(f.unit)
            ):
                return UNKNOWN
            self.emit(f.unit, site, target, "field_delegate", p)
            return UNKNOWN
        elif receiver == "owner" and f.stage in ("entry", "local", "element"):
            mode = "entry"
            token = recv.data.token
            if f.stage == "element" and (not recv.data.transferred or f.token != recv.data.token):
                return UNKNOWN
            staged = (
                *staged,
                (
                    f.unit,
                    site,
                    target,
                    "field_element_call" if f.stage == "element" else "field_wrapper",
                ),
            )
        elif receiver == "manager" and f.stage in ("entry", "local"):
            if not any(
                role(x) == "owner" or x.kind == "bound" and role(x.data[0]) == "owner"
                for x in env.values()
            ):
                return UNKNOWN
            mode = "manager"
            staged = (*staged, (f.unit, site, target, "field_manager"))
        else:
            return UNKNOWN
        if target.scope_id in f.active:
            self.count["recursion_refused"] += 1
            return UNKNOWN
        frame = Frame(target, env, p.add(gap="call-entered"), mode, f.depth + 1, staged, f.active, token)
        return self.execute(frame)

    def assign(self, f, t, x, node):
        if isinstance(t, ast.Name):
            if t.id == first(f.unit) and self.w.lens.defs[f.unit.qualname].owner:
                self.fail("changed_receiver")
            if isinstance(node, ast.Name) and (role(x) or x.kind in ("mapping", "bound")):
                copies = [
                    st
                    for st in f.unit.stmts
                    if isinstance(st, ir.IRCopyVar)
                    and st.target == t.id
                    and st.source == node.id
                    and _span(st) in (_span(t), _span(node))
                ]
                if len(copies) != 1:
                    self.fail("unverified_copy")
                x = x.at(copies[0], "alias", t.id)
            f.env[t.id] = x
        elif isinstance(t, ast.Attribute):
            v = self.expression(f, t.value)
            if role(v):
                site = self.index.store(f.unit, t)
                if not site:
                    self.fail("unverified_store")
                if t.attr in v.data.fields and role(v.data.fields[t.attr]):
                    self.fail("replaced_member")
                v.data.fields[t.attr] = x.at(site, "instance-store", t.attr)
        elif isinstance(t, ast.Subscript) and isinstance(t.value, ast.Name):
            v = f.env.get(t.value.id, UNKNOWN)
            if v.kind != "mapping":
                return
            key = literal(t.slice)
            st = self.index.at(f.unit, t, ir.IRStoreSubscr)
            raw = self.index.one(f.unit, st.index_var) if st else None
            if (
                key.kind != "literal"
                or type(key.data) is not str
                or not st
                or st.base_var != t.value.id
                or not isinstance(raw, ir.IRAssignConst)
                or raw.lit_val != key.data
            ):
                v.data.usable = False
                self.count["mutated_packet"] += 1
                return
            v.data.items[key.data] = x
            v.data.proof = v.data.proof.at(st, "mapping-store", key.data)
        else:
            for z in ast.walk(t):
                if isinstance(z, ast.Name) and isinstance(z.ctx, ast.Store):
                    f.env[z.id] = UNKNOWN

    def block(self, f, body):
        for n in body:
            self.tick()
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                if n.value is None:
                    continue
                value = self.expression(f, n.value)
                for target in n.targets if isinstance(n, ast.Assign) else (n.target,):
                    self.assign(f, target, value, n.value)
            elif isinstance(n, ast.Expr):
                self.expression(f, n.value)
            elif isinstance(n, ast.Return):
                return self.expression(f, n.value)
            elif isinstance(n, ast.Raise):
                return UNKNOWN
            elif isinstance(n, ast.If):
                condition = self.condition(f, n.test)
                if condition is None:
                    # Inspect the positive arm under a distinct conditional
                    # state. Its stores cannot leak into the negative arm.
                    branch = replace(f, env=fork(f.env), proof=f.proof.add(gap="branch-condition"))
                    try:
                        self.block(branch, n.body)
                    except Reject:
                        self.count["refused_branch"] += 1
                    f.proof = f.proof.add(gap="branch-condition")
                    condition = False
                ans = self.block(f, n.body if condition else n.orelse)
                if ans is not None:
                    return ans
            elif isinstance(n, ast.For):
                links = self.iteration(f.unit, n)
                span = self.index.call(f.unit, n.iter) if isinstance(n.iter, ast.Call) else None
                frame = f
                if links and span and links[0].operand_var == span.target:
                    frame = replace(f, consuming=span.stmt_id)
                value = self.expression(frame, n.iter)
                if self.lim.elements and links and f.stage == "handler" and role(value) == "owner":
                    self.elements(f, n, links, value)
                if links and f.stage == "callback" and f.consuming != -2:
                    proof = f.proof.at(links[0], "helper-iterator", "iter").at(
                        links[1], "helper-next", "next", "loop-entered"
                    )
                    branch = replace(f, env=fork(f.env), proof=proof, consuming=-2)
                    for x in ast.walk(n.target):
                        if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                            branch.env[x.id] = UNKNOWN
                    try:
                        self.block(branch, n.body)
                    except Reject:
                        self.count["refused_callback_branch"] += 1
                # The continuation may be reached with zero iterations.
                # Never transfer a packet modified inside an unmodeled loop.
                for z in ast.walk(n):
                    if (
                        isinstance(z, ast.Subscript)
                        and isinstance(z.ctx, ast.Store)
                        and isinstance(z.value, ast.Name)
                    ):
                        value = f.env.get(z.value.id, UNKNOWN)
                        if value.kind == "mapping":
                            value.data.usable = False
                    if isinstance(z, ast.Name) and isinstance(z.ctx, ast.Store) and z.id in f.env:
                        f.env[z.id] = UNKNOWN
                f.proof = f.proof.add(gap="loop-continuation")
            elif isinstance(
                n,
                (
                    ast.With,
                    ast.Try,
                    ast.Delete,
                    ast.AugAssign,
                    ast.While,
                    ast.Match,
                    ast.AsyncFor,
                    ast.AsyncWith,
                    ast.FunctionDef,
                    ast.ClassDef,
                ),
            ):
                self.count["unsupported_control"] += 1
                return UNKNOWN
        return None

    def nested_class(self, owner, unit, call):
        fn = call.func
        if not (
            isinstance(fn, ast.Attribute)
            and isinstance(fn.value, ast.Name)
            and fn.value.id == first(unit)
        ):
            return None
        if fn.attr in owner.data.fields:
            return None
        base = self.index.owner(owner.data.cls, fn.attr)
        if not base:
            return None
        decl = self.index.one(self.index.classes[base], fn.attr)
        if not isinstance(decl, ir.IRClassDef) or decl.decorator_vars:
            return None
        clas = self.w.units.get(decl.child_scope_id)
        if not clas or clas.qualname not in self.index.classes or not self.index.ordinary(clas.qualname):
            return None
        loaded = self.index.at(unit, fn, ir.IRLoadAttr)
        if not loaded or loaded.attr_name != fn.attr or loaded.base_var != first(unit):
            return None
        return clas.qualname, Proof().at(decl, "nested-class", clas.qualname).at(
            loaded, "class-load", fn.attr
        )

    def producer_call(self, f, call, obj, label):
        """Only bound, ordinary calls on the original receiver or its element."""
        site = self.index.call(f.unit, call)
        if (
            not site
            or not isinstance(call.func, ast.Attribute)
            or not isinstance(call.func.value, ast.Name)
        ):
            self.fail("unlinked_producer_call")
        expr = self.read(f, call.func)
        if expr.kind != "bound" or expr.data[0].data is not obj.data:
            self.fail("wrong_producer_receiver")
        target = self.index.method(obj.data.cls, expr.data[1])
        if not target:
            self.fail("unresolved_producer_call")
        args = self.operands(f, call, site)
        _, p = self.bind(target, obj, args, site, f.proof.add(expr))
        f.proof = p.add(gap="producer-call-completes")
        f.bridges = (*f.bridges, (f.unit, site, target, label))
        return site

    def generated(self, f, body, in_loop=False):
        """One actual yield of a freshly initialized child carrying a second field."""
        parent = f.env[first(f.unit)]
        for n in body:
            self.tick()
            if isinstance(n, ast.Assign) and len(n.targets) == 1:
                target = n.targets[0]
                call = n.value
                if isinstance(target, ast.Name) and isinstance(call, ast.Call):
                    nested = self.nested_class(parent, f.unit, call)
                    if nested:
                        site = self.index.call(f.unit, call)
                        if (
                            not site
                            or site.target != target.id
                            or self.index.one(f.unit, target.id) is not site
                        ):
                            self.fail("unlinked_child")
                        cls, edge = nested
                        args = self.operands(f, call, site)
                        anchor = f.proof.add(edge).at(site, "element-constructor", cls)
                        child = self.instance(cls, "element", args, anchor, site)
                        links = [
                            x
                            for x in child.data.fields.values()
                            if role(x) == "handler" and x.data is self.sibling.data
                        ]
                        if len(links) != 1:
                            self.fail("missing_handler_store")
                        f.env[target.id] = child
                        f.proof = f.proof.add(child, links[0])
                        continue
                    if not (
                        isinstance(call.func, ast.Name)
                        and call.func.id == "dict"
                        and self.index.builtin(f.unit, "dict")
                    ):
                        self.fail("opaque_element")
                value = self.expression(f, call)
                if isinstance(target, ast.Attribute):
                    base = self.expression(f, target.value)
                    if role(base) != "owner" or base.data is parent.data:
                        self.fail("wrong_element_store")
                    st = self.index.store(f.unit, target)
                    if not st:
                        self.fail("unlinked_element_store")
                    f.proof = f.proof.at(st, "element-store", target.attr)
                self.assign(f, target, value, call)
            elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Yield):
                name = n.value.value
                stmt = self.index.at(f.unit, n.value, ir.IRYieldStmt)
                if (
                    not isinstance(name, ast.Name)
                    or not stmt
                    or stmt.is_yield_from
                    or stmt.yielded_var != name.id
                ):
                    self.fail("unlinked_yield")
                result = f.env.get(name.id, UNKNOWN)
                if role(result) != "owner" or not result.data.transferred:
                    self.fail("wrong_yield")
                if not any(
                    role(x) == "handler" and x.data is self.sibling.data
                    for x in result.data.fields.values()
                ):
                    self.fail("stale_element")
                return result.via(f.proof).at(stmt, "yield", name.id, "yield-reached")
            elif isinstance(n, ast.For) and not in_loop:
                links = self.iteration(f.unit, n)
                if not links or not isinstance(n.iter, ast.Call):
                    self.fail("unlinked_generation")
                invoke = n.iter
                if isinstance(invoke.func, ast.Name) and invoke.func.id == "enumerate":
                    if (
                        not self.index.builtin(f.unit, "enumerate")
                        or len(invoke.args) != 1
                        or invoke.keywords
                        or not isinstance(invoke.args[0], ast.Call)
                    ):
                        self.fail("unverified_enumeration")
                    parent_site = self.index.call(f.unit, invoke)
                    if not parent_site:
                        self.fail("unverified_enumeration")
                    source = self.producer_call(f, invoke.args[0], parent, "field_element_source")
                    if parent_site.pos_args != ((source.target, False),):
                        self.fail("wrong_enumeration")
                    f.proof = f.proof.at(parent_site, "enumerate", "enumerate")
                else:
                    parent_site = self.producer_call(f, invoke, parent, "field_element_source")
                if links[0].operand_var != parent_site.target:
                    self.fail("wrong_iteration")
                f.proof = f.proof.at(links[0], "source-iterator", "iter").at(
                    links[1], "source-next", "next", "source-has-values"
                )
                for t in ast.walk(n.target):
                    if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                        if t.id in f.env:
                            self.fail("shadowed_generator")
                        f.env[t.id] = UNKNOWN
                return self.generated(f, n.body, True)
            elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
                fn = n.value.func
                if not isinstance(fn, ast.Attribute) or not isinstance(fn.value, ast.Name):
                    self.fail("unknown_element_effect")
                receiver = f.env.get(fn.value.id, UNKNOWN)
                if role(receiver) != "owner" or not receiver.data.transferred:
                    self.fail("wrong_preparation")
                self.producer_call(f, n.value, receiver, "field_element_prepare")
            elif not (
                isinstance(n, ast.Pass) or isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
            ):
                self.fail("unresolved_producer")
        self.fail("no_yield")

    def elements(self, f, loop, links, owner):
        """Authenticate iterator, generator body, packet, child write and consumer copy."""
        if (
            self.iterating
            or not isinstance(loop.iter, ast.Name)
            or not isinstance(loop.target, ast.Name)
        ):
            return
        if owner.data.token != f.token or loop.iter.id != links[0].operand_var:
            return
        method = self.index.method(owner.data.cls, "__iter__")
        if not method or not self.index.definition[method.scope_id][1].is_generator:
            return
        output = self.index.at(f.unit, loop.target, ir.IRCopyVar)
        if (
            not output
            or output.source != links[1].target
            or output.target != loop.target.id
            or output.may_read_unbound
        ):
            return
        if self.index.one(f.unit, loop.target.id) is not output:
            return
        self.count["iterators"] += 1
        node = self.index.node(method)
        attrs = {
            x.attr
            for x in members(node)
            if isinstance(x, ast.Attribute)
            and isinstance(x.value, ast.Name)
            and x.value.id == first(method)
        }
        for key in sorted(attrs):
            home = self.index.owner(owner.data.cls, key)
            sibling = self.index.assignments.get((home, key))
            if not sibling or key in owner.data.fields or (home, key) in self.index.replaced:
                continue
            self.iterating = True
            self.count["secondary_roots"] += 1
            try:
                parent = fork(owner)
                declaration = self.index.classes[sibling.declared]
                args = self.operands(
                    Frame(declaration, {}, sibling.proof, "declaration"), sibling.node, sibling.site
                )
                anchor = sibling.proof.at(sibling.site, "handler-constructor", sibling.handler)
                self.sibling = self.instance(sibling.handler, "handler", args, anchor, sibling.site)
                parent.data.fields[key] = self.sibling
                p = f.proof.add(parent).at(links[0], "iterator", loop.iter.id, "iterator-entered")
                env, p = self.bind(method, parent, Args(), links[0], p, operation="iterator-bind")
                producer = Frame(method, env, p, "produce", f.depth + 1, (), f.active, parent.data.token)
                element = self.generated(producer, node.body)
                expanded = element.at(links[1], "consumer-next", loop.iter.id).at(
                    output, "consumer-copy", loop.target.id
                )
                # This second receiver has an independent identity established at
                # the constructor and a physical handoff through the yield.
                env = fork(f.env)
                env[loop.target.id] = expanded
                continuation = Frame(
                    f.unit,
                    env,
                    expanded.proof,
                    "element",
                    f.depth + 1,
                    producer.bridges,
                    (),
                    element.data.token,
                )
                self.block(continuation, loop.body)
            except Reject:
                self.count["refused_element"] += 1
            finally:
                self.iterating = False

    def iteration(self, u, n):
        start = self.index.at(
            u,
            n.iter,
            ir_ops.IRUnaryOp,
            raw=True,
            test=lambda s: s.op is ir_ops.UnaryOpKind.ITER_INIT and not s.is_async_iteration,
        )
        if not start:
            return None
        item = self.index.at(
            u,
            n,
            ir_ops.IRUnaryOp,
            raw=True,
            test=lambda s: (
                s.op is ir_ops.UnaryOpKind.ITER_NEXT
                and s.operand_var == start.target
                and not s.is_async_iteration
            ),
        )
        if not item:
            return None
        return start, item

    def execute(self, f):
        if f.depth > self.lim.depth:
            self.fail("depth_limit")
        if f.unit.scope_id in f.active:
            self.fail("recursion_refused")
        self.contexts += 1
        if self.contexts > self.lim.contexts:
            self.fail("context_limit")
        f.active = (*f.active, f.unit.scope_id)
        result = self.block(f, self.index.node(f.unit).body)
        return result if result is not None else UNKNOWN


class Trial(Flow):
    def __init__(self, scanner, root, entry):
        self.index = scanner.index
        self.w = scanner.world
        self.lim = scanner.limits
        self.root = root
        self.entry = entry
        self.count = scanner.stats
        self.rows = []
        self.full = {}
        self.contexts = 0
        self.operations = 0
        self.managers = scanner.managers
        self.serial = 0
        self.creating = set()
        self.iterating = False
        self.sibling = UNKNOWN

    def compress(self, path):
        data = []
        for op, sid, label in path:
            u, st = self.w.layout[sid]
            data.append((op, norm(u.qualname), type(st).__name__, _span(st), norm(label)))
        digest = hashlib.sha256(
            json.dumps(list(stable(data)), separators=(",", ":")).encode()
        ).hexdigest()
        omit = {
            "class",
            "module-import",
            "import",
            "default",
            "field-load",
            "mapping-items",
            "mapping-default",
        }
        brief = [s for s in path if s.operation not in omit]
        if len(brief) + 1 > 64:
            redundant = {
                "object-default",
                "new-super",
                "parent-member",
                "capture",
                "template-packet",
                "empty-projection",
                "element-store",
                "dictionary",
                "class-load",
            }
            brief = [s for s in brief if s.operation not in redundant]
        pivot = next(s for s in path if s.operation == "class-field")
        brief.insert(brief.index(pivot) + 1, Step("full-path", pivot.site, digest))
        return tuple(brief)

    def emit(self, u, site, target, family, p):
        self.count["considered"] += 1
        if u.qualname not in self.index.funcs or target.qualname not in self.index.funcs:
            return
        if self.w.layout.get(site.stmt_id) != (u, site):
            self.fail("unlinked")
        end = Step("bind", site.stmt_id, target.qualname)
        if end not in p.path:
            self.fail("unsigned")
        if not {"class-field", "handler-load", "handler-constructor"} <= {x.operation for x in p.path}:
            self.fail("missing_field_support")
        # For earlier bridge calls include the later successful field use.
        # Order the signed endpoint last in every proposed direction.
        full = tuple(x for x in p.path if x != end) + (end,)
        if not p.gaps or any(x.site not in self.w.layout for x in full):
            self.fail("unlinked")
        if len(full) > self.lim.path:
            path = self.compress(full)
            if len(path) > self.lim.path:
                self.count["path_limit"] += 1
                return
            self.count["compressed"] += 1
        else:
            path = full
        row = Candidate(
            u.qualname, target.qualname, _span(site), site.stmt_id, family, "structural", path, p.gaps
        )
        self.full[row] = full
        self.rows.append(row)

    def launch(self, packet):
        root, entry = self.root, self.entry
        unit = self.index.classes[root.declared]
        p = root.proof.at(root.site, "handler-constructor", root.handler)
        actual = self.operands(Frame(unit, {}, p, "declaration"), root.node, root.site)
        self.handler = self.instance(root.handler, "handler", actual, p, root.site)
        start = entry.unit
        _, decl = self.index.definition[start.scope_id]
        if entry.tier == 0:
            p = Proof().at(decl, "local-caller", start.qualname, "caller-active")
            self.execute(Frame(start, {}, p, "local"))
            return
        carrier = self.provider(entry.carrier) if entry.carrier else None
        init = self.index.method(root.owner, "__init__")
        args = self.template_args(root.owner, init, entry, carrier)
        mark = self.w.definitions[root.owner][1]
        p = Proof().at(mark, "owner-template", root.owner, "external-owner")
        p = p.add(carrier, gap="external-initialization")
        owner = self.instance(root.owner, "owner", args, p, mark, template=True)
        if entry.tier == 1:
            receiver = owner
            p = owner.proof.at(decl, "entry-template", start.qualname, "external-entry")
            args = self.hypothetical(start, packet=packet)
            stage = "entry"
        else:
            home = self.w.lens.defs[start.qualname].owner
            if home and self.index.method(home, self.index.node(start).name) is not start:
                self.fail("protocol_method")
            receiver = Value("object", Obj(home, "manager")) if home else None
            p = owner.proof.at(decl, "parameter-template", entry.formal, "external-parameter")
            replacements = {entry.formal: owner}
            names = set()
            for n in members(self.index.node(start)):
                if not isinstance(n, ast.Call):
                    continue
                if (
                    isinstance(n.func, ast.Attribute)
                    and n.func.attr == "items"
                    and isinstance(n.func.value, ast.Name)
                ):
                    names.add(n.func.value.id)
                names.update(
                    x.value.id for x in n.keywords if x.arg is None and isinstance(x.value, ast.Name)
                )
            for name in sorted(names.intersection(params(start)) - {entry.formal, first(start)}):
                proof = (
                    Proof()
                    .at(decl, "mapping-template", name, "external-mapping")
                    .add(gap="existential-arguments")
                    .add(gap="open-keywords")
                )
                replacements[name] = mapping(proof=proof)
                p = p.add(proof)
            args = self.hypothetical(start, replacements.items(), packet)
            stage = "manager"
        env, p = self.bind(start, receiver, args, decl, p, operation="entry-shape")
        if packet is not None:
            if (
                packet.keys is not None
                and tuple(env[start.param_sig.kwarg_name].data.items) != packet.keys
            ):
                self.fail("residual_mismatch")
            if (
                packet.positional is not None
                and len(env[start.param_sig.vararg_name].data) != packet.positional
            ):
                self.fail("residual_mismatch")
        if entry.tier == 2 and env.get(entry.formal) is not owner:
            self.fail("parameter_mismatch")
        self.execute(Frame(start, env, p, stage, token=owner.data.token))


def identity(row):
    return row.caller, row.span, row.statement, row.target


def tier(row):
    return 2 if "external-parameter" in row.gaps else int("external-owner" in row.gaps)


def rank(row):
    return (
        tier(row),
        "existential-arguments" in row.gaps,
        len(row.gaps),
        len(row.path),
        row.gaps,
        row.path,
    )


class Scanner:
    """Source-only producer. Use a fresh instance for each World and scan."""

    def __init__(self, world, limits=Limits()):
        self.world = world
        self.limits = limits
        self.stats = Counter()
        self.count = self.stats
        self.index = Index(world, limits, self.stats)
        self.roots = ()
        self.full = {}
        self.out = {}
        self.support = {}
        self.witnesses = {}
        self.origins = defaultdict(set)
        self.managers = set()
        self.finished = False

    def packets(self, root, entry):
        u = entry.unit
        used = {
            n.id
            for n in members(self.index.node(u))
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
        }
        keywords = u.param_sig.kwarg_name in used
        positional = u.param_sig.vararg_name in used
        if not entry.tier or not (keywords or positional):
            yield None
            return
        init = self.index.method(root.handler, "__call__")
        avoid = set((*params(u), *params(init)))
        name = "_external_argument"
        while name in avoid:
            name += "_"
        choices = [(name,), ()]
        sig = init.param_sig
        ds = dict(sig.default_init_vars)
        required = tuple(x for x in sig.kwonly_params if x not in ds)
        for n in range(len(sig.pos_or_kw_params), 0, -1):
            trial = tuple(x for x in sig.pos_or_kw_params[n:] if x not in ds) + required
            if trial:
                choices.append(trial)
        names = tuple(dict.fromkeys(choices)) if keywords else (None,)
        sizes = (
            (1, 0, *range(2, min(self.limits.positions, self.limits.arity) + 1))
            if positional
            else (None,)
        )
        packets = (Packet(n, k) for n in sizes for k in names)
        for j, packet in enumerate(packets):
            if j >= self.limits.packets:
                self.stats["packet_limit"] += 1
                return
            yield packet
        if positional:
            self.stats["positional_limit"] += 1

    def collect(self, trial, packet):
        root, entry = trial.root, trial.entry
        carrier = (
            (entry.carrier.carrier, entry.carrier.attr, entry.carrier.cls)
            if entry.carrier
            else ("", "", "")
        )
        origin = (
            root.owner,
            root.declared,
            root.key,
            root.handler,
            entry.tier,
            entry.unit.qualname,
            entry.formal,
            entry.slot,
            *carrier,
        )
        for row in trial.rows:
            key = identity(row)
            rootkey = (*key, *origin)
            self.stats["candidate_paths"] += 1
            self.full[row] = trial.full[row]
            self.origins[key].add(origin)
            if rootkey not in self.support or rank(row) < rank(self.support[rootkey]):
                self.support[rootkey] = row
                self.witnesses[rootkey] = packet
            if key not in self.out or rank(row) < rank(self.out[key]):
                self.out[key] = row

    def scan(self, focus=None):
        if self.finished:
            raise RuntimeError("single-use scanner")
        self.finished = True
        allow = None if focus is None else frozenset(focus)
        if allow == frozenset():
            return ()
        self.roots = tuple(self.index.declarations())
        self.index.inventory(self.roots)
        for candidates in self.index.protocols.values():
            for u, _ in candidates:
                cls = self.world.lens.defs[u.qualname].owner
                if cls and self.index.ordinary(cls):
                    self.managers.add(cls)
        for root in self.roots:
            slots = set()
            for method in self.index.methods(root.owner):
                for n in members(self.index.node(method)):
                    if (
                        isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Attribute)
                        and isinstance(n.func.value, ast.Attribute)
                    ):
                        base = n.func.value
                        if isinstance(base.value, ast.Name) and base.value.id == first(method):
                            slots.add(base.attr)
            for u in self.index.methods(root.owner):
                if self.index.node(u).name != "__init__":
                    continue
                for n in members(self.index.node(u)):
                    if not (
                        isinstance(n, ast.Assign)
                        and len(n.targets) == 1
                        and isinstance(n.targets[0], ast.Attribute)
                        and isinstance(n.value, ast.Call)
                    ):
                        continue
                    if n.targets[0].attr not in slots:
                        continue
                    result = self.index.reference(u, n.value.func)
                    if result and result[0] != root.owner and self.index.ordinary(result[0]):
                        self.managers.add(result[0])
        for root in self.roots:
            supported = False
            for j, entry in enumerate(self.index.starts(root)):
                if j >= self.limits.width:
                    self.stats["width_limit"] += 1
                    break
                self.stats["entries"] += 1
                self.stats[("local_entries", "owner_templates", "parameter_templates")[entry.tier]] += 1
                for packet in self.packets(root, entry):
                    self.stats["searched"] += 1
                    trial = Trial(self, root, entry)
                    try:
                        trial.launch(packet)
                    except Reject:
                        pass
                    self.stats["operations"] += trial.operations
                    if trial.rows:
                        supported = True
                        self.collect(trial, packet)
                        break
            if supported:
                self.stats["supported_roots"] += 1
        self.stats["enumerated"] = len(self.out)
        self.stats["external_templates"] = (
            self.stats["owner_templates"] + self.stats["parameter_templates"]
        )
        self.stats["existential"] = sum("existential-arguments" in row.gaps for row in self.out.values())
        self.stats["fully_shaped"] = len(self.out) - self.stats["existential"]
        for row in self.out.values():
            self.stats[("local", "owner", "parameter")[tier(row)] + "_directions"] += 1
        rows = tuple(sorted(row for row in self.out.values() if allow is None or row.statement in allow))
        self.stats["rows"] = len(rows)
        return rows


def scan(world, focus=None, limits=Limits()):
    return Scanner(world, limits).scan(focus)
