"""Small immutable evidence records and shape-only native call binding.

No value is asserted into PythonStAn. The native binder sees distinct opaque
arguments so that a returned plan can be traced back to those exact operands.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import NamedTuple

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_search_v31 import first
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingErrorKind,
    BindingPlan,
    CallArguments,
    CallBindingError,
    CallBindProcessor,
    KeywordExpansion,
    OpenCallBinding,
    StarredArgument,
)

WIDTH = 64
DEPTH = 24
PATH = 44
MAX_KEYS = 128
MAX_ARGS = 96


class Step(NamedTuple):
    operation: str
    site: int
    symbol: str


@dataclass(frozen=True, slots=True)
class Proposal:
    caller: str
    target: str
    span: tuple[int, int, int, int]
    statement: int
    family: str
    level: str
    path: tuple[Step, ...]
    gaps: tuple[str, ...]


class Ref(NamedTuple):
    uid: int
    name: str
    before: int | None


class Frame(NamedTuple):
    uid: int
    site: int
    actuals: tuple
    iteration: tuple | None = None


class Mapping(NamedTuple):
    site: int
    flavor: str
    cls: str
    env: tuple


class Token(NamedTuple):
    kind: str
    name: str
    path: tuple[Step, ...] = ()
    gaps: tuple[str, ...] = ()
    data: object = None

    def hop(self, op, site, symbol, *gaps):
        return self._replace(path=(*self.path, Step(op, site, symbol)), gaps=merge(self.gaps, gaps))

    def uncertain(self, *gaps):
        return self._replace(gaps=merge(self.gaps, gaps))

    def via(self, *others):
        steps = []
        missing = []
        for x in others:
            if x is not None:
                steps.extend(x.path)
                missing.extend(x.gaps)
        return self._replace(
            path=tuple(dict.fromkeys((*steps, *self.path))),
            gaps=merge(self.gaps, missing),
        )


def merge(a, b):
    return tuple(sorted(set(a).union(b)))


def trim(it, stats, cap=WIDTH):
    out = {}
    for i, x in enumerate(it):
        if i >= cap * 5:
            stats["width_examined_limit"] += 1
            break
        if x is None:
            continue
        if len(x.path) > PATH:
            stats["path_limit"] += 1
            continue
        tag = (x.kind, x.name, x.data, x.path)
        if tag not in out or x.gaps < out[tag].gaps:
            out[tag] = x
        if len(out) > cap:
            stats["width_limit"] += 1
            break
    return tuple(
        sorted(
            out.values(),
            key=lambda x: (len(x.gaps), len(x.path), x.kind, x.name, x.path, x.gaps),
        )[:cap]
    )


def ids_of(sig):
    if not sig:
        return ()
    return (
        *sig.posonly_params,
        *sig.pos_or_kw_params,
        *sig.kwonly_params,
        sig.vararg_name,
        sig.kwarg_name,
    )


def unique(xs):
    return xs[0] if len(xs) == 1 else None


def isdef(st):
    return isinstance(st, (ir.IRFuncDef, ir.IRClassDef))


def qlast(q):
    return q.rsplit(".", 1)[-1]


def terminal(st):
    return (
        isinstance(st, ir.IRCallStmt) and st.generator_body is None and st.subscript_delete is None
    )


class Source:
    def __init__(self, world):
        self.w = world
        self.lens = world.lens
        self.mods = {u.qualname: u for u in world.units.values() if u.kind is ir.ScopeKind.MODULE}
        self.known = {
            q: v[0]
            for q, v in world.keys.items()
            if len(v) == 1
            and q not in world.lens.ambiguous
            and v[0].module_qualname not in world.tainted
        }
        self.atoms = defaultdict(list)
        self.pos = {}
        self.uses = defaultdict(list)
        self.writes = defaultdict(list)
        self.returns = defaultdict(list)
        self.defs = {}
        self.imports = defaultdict(list)
        self.selfstores = defaultdict(list)
        self.dynamic = set()
        self.attrs = defaultdict(list)
        self.calls = []
        self.call_spans = defaultdict(list)
        self.class_spans = defaultdict(list)
        self.bool_spans = defaultdict(list)
        self.controls = set()
        self.attr_mutations = set()
        self.wild = set()
        self.unstable = set()
        self.effects = []
        self.stats = Counter()
        self.binder = CallBindProcessor()
        for mod, tree in sorted(self.lens.modules.items()):
            for n in ast.walk(tree):
                if isinstance(n, ast.Call):
                    self.call_spans[mod, _span(n)].append(n)
                    if getattr(n.func, "id", getattr(n.func, "attr", None)) in {
                        "exec",
                        "eval",
                        "globals",
                        "locals",
                        "vars",
                        "setattr",
                        "delattr",
                    }:
                        self.dynamic.add(mod)
                    if (
                        isinstance(n.func, ast.Name)
                        and n.func.id in {"setattr", "delattr"}
                        and len(n.args) > 1
                    ):
                        key = n.args[1]
                        self.attr_mutations.add(
                            key.value
                            if isinstance(key, ast.Constant) and type(key.value) is str
                            else "*"
                        )
                elif isinstance(n, ast.BoolOp):
                    self.bool_spans[mod, _span(n)].append(n)
                elif isinstance(n, ast.ClassDef):
                    self.class_spans[mod, _span(n)].append(n)
                elif isinstance(n, ast.Global):
                    self.unstable.update((mod, k) for k in n.names)
                elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Del):
                    self.unstable.add((mod, n.id))
                elif isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names):
                    self.wild.add(mod)
        for u in sorted(world.units.values(), key=lambda z: (z.qualname, z.scope_id)):
            if self.known.get(u.qualname) is not u:
                continue
            parent = world.units.get(u.parent_scope_id)
            for offset, st in enumerate(u.stmts):
                self.pos[st.stmt_id] = offset
                if isinstance(st, ir.IRJumpCond):
                    self.controls.add(u.scope_id)
                for raw in ir.stmt_write_vars(st):
                    self.writes[u.scope_id, raw].append(st)
                for raw in ir.stmt_read_vars(st):
                    self.uses[u.scope_id, raw].append(st)
                if st.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                if isdef(st):
                    self.defs[st.child_scope_id] = st
                elif isinstance(st, ir.IRReturnStmt):
                    if st.value_var:
                        self.returns[u.scope_id].append(st)
                elif isinstance(st, ir.IRStoreAttr):
                    self.attrs[st.attr_name].append((u, st))
                    if parent and parent.kind is ir.ScopeKind.CLASS and first(u) == st.base_var:
                        self.selfstores[parent.qualname, st.attr_name].append((u, st))
                elif isinstance(st, ir.IRLoadAttr):
                    self.atoms[st.attr_name].append((u, st))
                elif isinstance(st, ir.IRImportStmt):
                    self.imports[st.imported_symbol].append((u, st))
                elif terminal(st):
                    self.calls.append((u, st))
        self.stats.update(scopes=len(self.known), calls=len(self.calls), statements=len(self.pos))

    def defined(self, u, key):
        return unique(self.writes.get((u.scope_id, key), ()))

    def written(self, u, key, before=None):
        defs = self.writes.get((u.scope_id, key), ())
        if before is None or before not in self.pos:
            return defs
        return tuple(d for d in defs if self.pos[d.stmt_id] < self.pos[before])

    def call(self, u, st):
        return unique(self.call_spans.get((u.module_qualname, _span(st)), ()))

    def _pack(self, u, st, raw, kind):
        obj = self.defined(u, raw)
        if not isinstance(obj, ir.IRAllocObj) or obj.alloc_kind != kind:
            return None
        if self.uses[u.scope_id, raw] != [st] or self.pos[obj.stmt_id] >= self.pos[st.stmt_id]:
            return None
        if len(obj.elem_vars) > MAX_ARGS:
            return None
        if kind == "tuple":
            return tuple(Ref(u.scope_id, x, obj.stmt_id) for x in obj.elem_vars)
        call = self.call(u, st)
        # Mutable keyword packs require fresh, inline literals. A single
        # lexical use does not rule out mutation from another module.
        if (
            not raw.startswith("$")
            or not call
            or not any(
                k.arg is None and isinstance(k.value, ast.Dict) and _span(k.value) == _span(obj)
                for k in call.keywords
            )
        ):
            return None
        if len(obj.key_vars) != len(obj.elem_vars):
            return None
        result = {}
        for key, x in zip(obj.key_vars, obj.elem_vars):
            k = self.defined(u, key)
            if not isinstance(k, ir.IRAssignConst):
                return None
            label = k.lit_val if type(k.lit_val) is str else None
            result[label] = Ref(u.scope_id, x, obj.stmt_id)
        return tuple(result.items())

    def _positional_args(self, u, call, mark):
        args = []
        for raw, star in call.pos_args:
            if not star:
                args.append(mark(Ref(u.scope_id, raw, call.stmt_id)))
                continue
            source = self.defined(u, raw)
            if isinstance(source, ir.IRAssignConst) and type(source.lit_val) in (
                int,
                bool,
                float,
                type(None),
            ):
                return None
            items = self._pack(u, call, raw, "tuple")
            args.append(StarredArgument(None if items is None else tuple(map(mark, items))))
        return tuple(args)

    def _keyword_args(self, u, call, mark):
        keys = []
        for key, raw in call.kw_args:
            if key is not None:
                keys.append((key, mark(Ref(u.scope_id, raw, call.stmt_id))))
                continue
            source = self.defined(u, raw)
            if isinstance(source, ir.IRAssignConst) or (
                isinstance(source, ir.IRAllocObj) and source.alloc_kind in ("tuple", "list", "set")
            ):
                return None
            items = self._pack(u, call, raw, "dict")
            keys.append(
                KeywordExpansion(None if items is None else tuple((k, mark(v)) for k, v in items))
            )
        return tuple(keys)

    def _native_arguments(self, u, call, mark, supplied):
        if supplied is not None:
            return CallArguments(tuple(map(mark, supplied)))
        pos = self._positional_args(u, call, mark)
        if pos is None:
            return None
        kw = self._keyword_args(u, call, mark)
        return None if kw is None else CallArguments(pos, kw)

    def _open_conflict(self, sig, packet, defaults, bound):
        """An unknown expansion may fill a compatible hole but cannot undo a conflict."""
        pos, kw = packet.positional, packet.keywords
        minimum = CallArguments(
            tuple(x for x in pos if not isinstance(x, StarredArgument) or x.elements is not None),
            tuple(x for x in kw if not isinstance(x, KeywordExpansion) or x.items is not None),
        )
        check = self.binder.bind_call_arguments(sig, minimum, defaults, bound_self=bound)
        if not isinstance(check, CallBindingError):
            return False
        if check.kind is not BindingErrorKind.MISSING_ARGUMENT:
            return True
        missing_pos = len(pos) > len(minimum.positional)
        missing_kw = len(kw) > len(minimum.keywords)
        if missing_pos == missing_kw:
            return False
        unsupported = sig.kwonly_params if missing_pos else sig.posonly_params
        return check.parameter in unsupported

    def bind(self, u, call, fn, receiver=None, *, supplied=None):
        """Return a concrete syntactic frame, an explicit gap, or a definite refusal."""
        if not fn or not fn.param_sig:
            return None
        if supplied is None and len(call.pos_args) + len(call.kw_args) > MAX_ARGS:
            return None
        self.stats["native_binds"] += 1
        links = OperandLinks()
        defaults = {
            raw: links.mark(Ref(fn.parent_scope_id, raw, None))
            for _, raw in fn.param_sig.default_init_vars
        }
        bound = links.mark(receiver) if receiver is not None else None
        packet = self._native_arguments(u, call, links.mark, supplied)
        if packet is None:
            self.stats["invalid_spread"] += 1
            return None
        result = self.binder.bind_call_arguments(fn.param_sig, packet, defaults, bound_self=bound)
        if isinstance(result, BindingPlan):
            self.stats["bound"] += 1
            return Frame(fn.scope_id, call.stmt_id, links.named(result.named))
        if isinstance(result, OpenCallBinding):
            if self._open_conflict(fn.param_sig, packet, defaults, bound):
                self.stats["open_conflict_rejected"] += 1
                return None
            self.stats["unresolved_arity"] += 1
            return "open-" + result.reason
        self.stats["arity_rejected"] += 1
        return None
