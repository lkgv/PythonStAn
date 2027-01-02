"""Conditional source paths for imported callbacks, decorators and closures.

Input is a read-only witness_world_v31.World built from the same source and IR.
scan() emits no facts, closures or labels. Every site refers to that World alone.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, replace
from typing import NamedTuple

from pythonstan.frontend.semantic_index_v31 import production
from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
    CallBindProcessor,
)


class Step(NamedTuple):
    operation: str
    site: int
    symbol: str


class Candidate(NamedTuple):
    caller: str
    target: str
    span: tuple[int, int, int, int]
    statement: int
    family: str
    level: str
    path: tuple[Step, ...]
    gaps: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Limits:
    depth: int = 16
    activation: int = 6
    alternatives: int = 12
    arity: int = 96
    path: int = 64
    contexts: int = 64
    rounds: int = 5


@dataclass(frozen=True, slots=True)
class Proof:
    path: tuple[Step, ...] = ()
    gaps: tuple[str, ...] = ()

    def chain(self, *parts, issue=None):
        seq = list(self.path)
        gaps = set(self.gaps)
        for x in parts:
            if isinstance(x, Step):
                seq.append(x)
            else:
                p = x if isinstance(x, Proof) else x.proof
                seq.extend(p.path)
                gaps.update(p.gaps)
        if issue:
            gaps.add(issue)
        return Proof(tuple(dict.fromkeys(seq)), tuple(sorted(gaps)))


@dataclass(eq=False, slots=True)
class Frame:
    """Call-local argument substitution and the actual lexical parent, if any."""

    unit: ir.IRScopeUnit
    parent: Frame | None
    proof: Proof
    entry: int | None
    depth: int
    actual: dict
    packs: dict
    serial: int


@dataclass(frozen=True, slots=True)
class Ref:
    frame: Frame
    name: str
    at: int


@dataclass(frozen=True, slots=True)
class Args:
    args: tuple = ()
    keys: tuple = ()
    star: bool = False
    dstar: bool = False

    def extend(self, explicit):
        return Args(
            self.args + explicit.args,
            tuple(dict((*self.keys, *explicit.keys)).items()),
            self.star or explicit.star,
            self.dstar or explicit.dstar,
        )


@dataclass(eq=False, frozen=True, slots=True)
class Value:
    """A source value with an allocation key, never a points-to fact."""

    kind: str
    name: str
    proof: Proof
    home: Frame | None = None
    token: tuple = ()
    receiver: Value | None = None
    prefix: Args = Args()
    attrs: tuple = ()
    descriptor: str = ""
    route: str = ""

    def then(self, *parts, issue=None, **changes):
        return replace(self, proof=self.proof.chain(*parts, issue=issue), **changes)


def _first(unit):
    sig = unit.param_sig
    if sig is not None:
        poses = (*sig.posonly_params, *sig.pos_or_kw_params)
        if poses:
            return poses[0]
    return None


def _names(unit):
    sig = unit.param_sig
    if sig is None:
        return ()
    return tuple(
        k
        for k in (
            *sig.posonly_params,
            *sig.pos_or_kw_params,
            *sig.kwonly_params,
            sig.vararg_name,
            sig.kwarg_name,
        )
        if k
    )


def _partial_possible(sig, params):
    """An unresolved unpack can license only a structural hypothesis.

    Reject fixed contradictions even when the rest of the pack is unknown.
    """
    pos = (*sig.posonly_params, *sig.pos_or_kw_params)
    if len(params.args) > len(pos) and not sig.vararg_name:
        return False
    assigned = set(pos[: len(params.args)])
    named = set()
    for k, _ in params.keys:
        if k in named:
            return False
        named.add(k)
        if k in sig.pos_or_kw_params or k in sig.kwonly_params:
            if k in assigned:
                return False
            assigned.add(k)
        elif not sig.kwarg_name:
            return False
    default = dict(sig.default_init_vars)
    for k in (*pos, *sig.kwonly_params):
        if k in assigned or k in default:
            continue
        if params.dstar and k not in sig.posonly_params:
            continue
        if (
            params.star
            and k in pos
            and not any(p in named for p in pos[: pos.index(k)] if p in sig.pos_or_kw_params)
        ):
            continue
        return False
    return True


def _binder(unit, params, home, definition):
    """Use the native binder, including defaults and both aggregate tails."""
    sig = unit.param_sig
    if sig is None or params.star or params.dstar:
        return None
    table = OperandLinks()
    marker = table.mark

    defaults = {v: marker(Ref(home, v, definition)) for _, v in sig.default_init_vars}
    arguments = CallArguments(
        tuple(map(marker, params.args)), tuple((k, marker(v)) for k, v in params.keys)
    )
    result = CallBindProcessor().bind_call_arguments(sig, arguments, defaults)
    if not isinstance(result, BindingPlan):
        return None
    actual = dict(table.named(result.named))
    packs = {}
    if result.varargs:
        k, items = result.varargs
        packs[k] = Args(args=table.positional(items))
    if result.kwargs:
        k, items = result.kwargs
        packs[k] = Args(keys=table.named(items))
    return actual, packs


def _site(st, tag, text):
    return Step(tag, st.stmt_id, str(text))


def _key(v):
    return v.kind, v.name, v.token, v.receiver.token if v.receiver else ()


class Relay:
    """Bounded, context-local source search. Use a fresh instance per World."""

    def __init__(self, world, limits=Limits()):
        self.w = world
        self.lim = limits
        self.count = Counter()
        self.fun = {
            q: us[0]
            for q, us in world.keys.items()
            if len(us) == 1
            and us[0].kind.name == "FUNCTION"
            and q not in world.lens.ambiguous
            and production(us[0].module_qualname)
        }
        self.mods = {
            u.module_qualname: u
            for u in world.units.values()
            if u.kind.name == "MODULE" and production(u.module_qualname)
        }
        self.mod_alias = {}
        for name in sorted(self.mods):
            base = name.removeprefix("src.")
            self.mod_alias[base] = name if base not in self.mod_alias else None
        self.locations = {}
        self.retention = {}
        self.conditions = {}
        self.loop_targets = defaultdict(list)
        self.returns = defaultdict(list)
        self.function = {}
        self.declaration = {}
        self.application = {}
        self.calls = defaultdict(list)
        self.stores = defaultdict(list)
        self.fields = defaultdict(list)
        self.mutations = defaultdict(list)
        self.names = {}
        self.callback_params = defaultdict(set)
        self.indirect = set()
        self.listener_units = set()
        self.called_fields = set()
        self.mutated_classes = set()
        self.replaced_primitives = set()
        self.foreign_stores = set()
        self.roots = {}
        self.active = set()
        self.lookup_cache = {}
        self.frames = {}
        self.bodies = defaultdict(int)
        self.pending = deque()
        self.queued = set()
        self.sites = {}
        self.installs = defaultdict(dict)
        self.readers = {}
        self.output = {}
        self.dormant = {}
        self.activated = set()
        self.traces = {}
        self.scanned = {}
        self.disabled = set()
        self.field_reads = defaultdict(set)
        self._serial = 0
        self._index()

    def _index(self):
        for mod, tree in self.w.lens.modules.items():
            if mod not in self.mods:
                continue
            self._guards(mod, tree)
            for n in ast.walk(tree):
                if (
                    isinstance(n, ast.Assign)
                    and len(n.targets) == 1
                    and isinstance(n.targets[0], ast.Attribute)
                    and isinstance(n.value, (ast.ListComp, ast.Name))
                ):
                    self.retention[mod, _span(n.targets[0])] = n.value
                if isinstance(n, (ast.Call, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self.locations[mod, _span(n)] = n
        for u in self.w.units.values():
            if u.module_qualname not in self.mods:
                continue
            self.names[u.scope_id] = _names(u)
            for index, st in enumerate(u.stmts):
                if st.stmt_id in u.compiler_only_dispatch_ids:
                    continue
                if isinstance(st, ir.IRFuncDef):
                    self._definition(u, st, index)
                elif isinstance(st, ir.IRReturnStmt) and st.value_var:
                    self.returns[u.scope_id].append(st)
                elif isinstance(st, ir.IRStoreAttr):
                    self.stores[u.scope_id].append(st)
                    root = self.w.lens.imports.get(u.module_qualname, {}).get(st.base_var)
                    local = self._single(u, st.base_var)
                    if isinstance(local, ir.IRImportStmt) and not local.imported_symbol:
                        root = local.module_qualname
                    if root and root + "." + st.attr_name in self.primitives:
                        self.replaced_primitives.add(root + "." + st.attr_name)
                    self.mutations[u.scope_id, st.base_var, st.attr_name].append(st)
                    if st.base_var == _first(u):
                        owner = self.w.units.get(u.parent_scope_id)
                        if owner and owner.qualname in self.w.classes:
                            self.fields[owner.qualname, st.attr_name].append((u, st))
            for st in u.stmts:
                if (
                    isinstance(st, ir.IRCallStmt)
                    and st.stmt_id not in u.compiler_only_dispatch_ids
                    and st.stmt_id not in self.application
                    and isinstance(self.locations.get((u.module_qualname, _span(st))), ast.Call)
                ):
                    self.calls[u.scope_id].append(st)
                    self.sites[st.stmt_id] = st
            formal = set(self.names[u.scope_id])
            for c in self.calls[u.scope_id]:
                raw = c.func_var
                for _ in range(self.lim.depth):
                    span = _span(c)
                    if any(
                        loop[:2] <= span[:2] and span[2:] <= loop[2:]
                        for loop, _ in self.loop_targets.get((u.module_qualname, raw), ())
                    ):
                        self.listener_units.add(u.scope_id)
                        break
                    prior = self._single(u, raw)
                    if isinstance(prior, ir.IRLoadAttr):
                        self.called_fields.add(prior.attr_name)
                    if not isinstance(prior, ir.IRCopyVar):
                        break
                    raw = prior.source
                for arg, _ in c.pos_args:
                    if arg in formal:
                        self.callback_params[u.scope_id].add(arg)
                for _, arg in c.kw_args:
                    if arg in formal:
                        self.callback_params[u.scope_id].add(arg)
                if c.func_var in formal:
                    self.callback_params[u.scope_id].add(c.func_var)
            for item in u.stmts:
                if isinstance(item, ir.IRAllocObj) and item.alloc_kind == "tuple":
                    self.callback_params[u.scope_id].update(formal.intersection(item.elem_vars))
                if isinstance(item, ir_ops.IRUnaryOp) and item.op.name == "ITER_NEXT":
                    self.indirect.add(u.scope_id)
                if isinstance(item, ir.IRLoadSubscr) and item.base_var in formal:
                    self.indirect.add(u.scope_id)
                if u.kind.name == "FUNCTION":
                    for dest in ir.stmt_write_vars(item):
                        if dest in u.global_vars:
                            self.foreign_stores.add((self.mods[u.module_qualname].scope_id, dest))
                        if dest in u.free_vars:
                            origin = self.w.units.get(u.parent_scope_id)
                            while origin and dest not in origin.cell_vars:
                                origin = self.w.units.get(origin.parent_scope_id)
                            if origin:
                                self.foreign_stores.add((origin.scope_id, dest))
                if isinstance(item, ir.IRLoadAttr) and item.base_var == _first(u):
                    self.field_reads[u.scope_id].add(item.attr_name)
                if isinstance(item, ir.IRCopyVar) and item.source in formal:
                    self.callback_params[u.scope_id].add(item.source)
                if isinstance(item, ir.IRStoreAttr) and item.value_var in formal:
                    self.callback_params[u.scope_id].add(item.value_var)
            self.callback_params[u.scope_id].update(formal & u.cell_vars)
        self.count.update(
            units=len(self.names),
            authored_calls=len(self.sites),
            applications=len(self.application),
            declarations=len(self.function),
        )

    @staticmethod
    def _stops(body):
        if not body:
            return False
        last = body[-1]
        return isinstance(last, (ast.Return, ast.Raise)) or (
            isinstance(last, ast.If) and Relay._stops(last.body) and Relay._stops(last.orelse)
        )

    def _guards(self, mod, tree):
        """Retain simple if/else tests and preceding early exits in their owning scope."""

        def block(body, terms):
            for n in body:
                visit(n, terms)
                if isinstance(n, ast.If):
                    if self._stops(n.body):
                        terms = (*terms, (n.test, False))
                    if self._stops(n.orelse):
                        terms = (*terms, (n.test, True))
                if isinstance(n, (ast.Return, ast.Raise)):
                    terms = (*terms, (ast.Constant(value=False), True))

        def visit(n, terms):
            if isinstance(n, ast.For):
                for x in ast.walk(n.target):
                    if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store):
                        self.loop_targets[mod, x.id].append((_span(n), _span(x)))
            if terms and isinstance(
                n, (ast.expr, ast.Return, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            ):
                self.conditions[mod, _span(n)] = terms
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                block(n.body, ())
                for d in n.decorator_list:
                    visit(d, terms)
            elif isinstance(n, ast.If):
                visit(n.test, terms)
                block(n.body, (*terms, (n.test, True)))
                block(n.orelse, (*terms, (n.test, False)))
            elif isinstance(n, ast.IfExp):
                visit(n.test, terms)
                visit(n.body, (*terms, (n.test, True)))
                visit(n.orelse, (*terms, (n.test, False)))
            elif not isinstance(n, ast.Lambda):
                for c in ast.iter_child_nodes(n):
                    visit(c, terms)

        block(tree.body, ())

    _unknown = object()

    def _known(self, item, depth):
        if depth <= 0:
            return self._unknown
        if isinstance(item, Value):
            return item if item.kind == "fn" else self._unknown
        if not isinstance(item, Ref):
            return self._unknown
        frame, name = item.frame, item.name
        if name in frame.packs:
            return frame.packs[name]
        if name in frame.unit.free_vars:
            p = frame.parent
            while p and p.unit.kind.name != "MODULE":
                if p.unit.kind.name != "CLASS" and name in p.unit.cell_vars:
                    return self._known(Ref(p, name, item.at), depth - 1)
                p = p.parent
        if name in frame.actual:
            if any(
                row.stmt_id < item.at for row in self.w.binding.get((frame.unit.scope_id, name), ())
            ):
                return self._unknown
            return self._known(frame.actual[name], depth - 1)
        st = self._single(frame.unit, name)
        if st and st.stmt_id < item.at:
            if isinstance(st, ir.IRLoadSubscr):
                index = self._single(frame.unit, st.index_var)
                source = self._single(frame.unit, st.base_var)
                if (
                    isinstance(index, ir.IRAssignConst)
                    and type(index.lit_val) is int
                    and isinstance(source, ir.IRCallStmt)
                    and source.func_var == "$opaque_unpack"
                ):
                    holders = self.lookup(frame, st.base_var, st.stmt_id, depth - 1)
                    if len(holders) == 1 and holders[0].kind == "tuple":
                        items = holders[0].prefix.args
                        if -len(items) <= index.lit_val < len(items):
                            return self._known(items[index.lit_val], depth - 1)
            if isinstance(st, ir.IRAssignConst):
                return st.lit_val
            if isinstance(st, ir.IRCopyVar):
                return self._known(Ref(frame, st.source, st.stmt_id), depth - 1)
            if isinstance(st, ir.IRFuncDef) and not st.decorator_vars:
                val = self.lookup(frame, name, item.at, depth - 1)
                if len(val) == 1 and val[0].kind == "fn":
                    return val[0]
        return self._unknown

    def _test(self, frame, st, n, depth):
        if depth <= 0:
            return self._unknown

        def val(x):
            return self._test(frame, st, x, depth - 1)

        if isinstance(n, ast.Constant) and type(n.value) in (int, float, bool, str, type(None)):
            return n.value
        if isinstance(n, ast.Name):
            return self._known(Ref(frame, n.id, st.stmt_id), depth - 1)
        if isinstance(n, ast.Subscript) and isinstance(n.slice, ast.Constant):
            pack = val(n.value)
            i = n.slice.value
            if isinstance(pack, Args) and type(i) is int and -len(pack.args) <= i < len(pack.args):
                return self._known(pack.args[i], depth - 1)
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and len(n.args) == 1
            and not n.keywords
        ):
            k = n.func.id
            if (
                k in frame.unit.local_vars
                or k in frame.unit.free_vars
                or self.w.binding.get((self.mods[frame.unit.module_qualname].scope_id, k))
            ):
                return self._unknown
            arg = val(n.args[0])
            if k == "len" and isinstance(arg, Args):
                return len(arg.args) + len(arg.keys)
            if k == "callable" and arg is not self._unknown:
                return isinstance(arg, Value) and arg.kind == "fn"
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            a = val(n.operand)
            if a is not self._unknown:
                return not self._truth(a)
        if isinstance(n, ast.BoolOp):
            unknown = False
            for expr in n.values:
                a = val(expr)
                if a is self._unknown:
                    unknown = True
                elif isinstance(n.op, ast.And) and not self._truth(a):
                    return False
                elif isinstance(n.op, ast.Or) and self._truth(a):
                    return True
            return self._unknown if unknown else isinstance(n.op, ast.And)
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            a, b = val(n.left), val(n.comparators[0])
            if a is self._unknown or b is self._unknown:
                return self._unknown
            op = n.ops[0]
            if isinstance(op, (ast.Is, ast.IsNot)) and (a is None or b is None):
                return (a is b) == isinstance(op, ast.Is)
            if (
                type(a) in (int, float, str, bool, type(None))
                and type(a) is type(b)
                and isinstance(op, (ast.Eq, ast.NotEq))
            ):
                return (a == b) == isinstance(op, ast.Eq)
        return self._unknown

    @staticmethod
    def _truth(value):
        return bool(value.args or value.keys) if isinstance(value, Args) else bool(value)

    def _branch(self, frame, st):
        unknown = False
        for test, wanted in self.conditions.get((frame.unit.module_qualname, _span(st)), ()):
            observed = self._test(frame, st, test, self.lim.depth)
            if observed is self._unknown:
                unknown = True
            elif self._truth(observed) != wanted:
                return False
        return None if unknown else True

    def _definition(self, u, st, index):
        child = self.w.units.get(st.child_scope_id)
        n = self.locations.get((u.module_qualname, _span(st)))
        if (
            not child
            or self.fun.get(child.qualname) is not child
            or not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            or child.parent_scope_id != u.scope_id
            or st.target_var != n.name
        ):
            return
        writes = self.w.binding.get((u.scope_id, st.target_var), ())
        stages = []
        source = st.target_var
        for i, operand in enumerate(reversed(st.decorator_vars), start=1):
            if index + i == len(u.stmts):
                break
            stage = u.stmts[index + i]
            if (
                not isinstance(stage, ir.IRCallStmt)
                or stage.func_var != operand
                or stage.pos_args != ((source, False),)
                or stage.kw_args
                or not stage.target
            ):
                break
            stages.append(stage)
            self.application[stage.stmt_id] = stage
            source = stage.target
        if (
            len(writes) != 1 + bool(st.decorator_vars)
            or source != st.target_var
            or len(stages) != len(n.decorator_list)
            or len(stages) != len(st.decorator_vars)
            or tuple(_span(a) for a in stages)
            != tuple(_span(d) for d in reversed(n.decorator_list))
        ):
            self.count["ambiguous_definition"] += 1
            return
        self.function[child.qualname] = st
        self.declaration[u.scope_id, st.target_var] = st, tuple(stages)

    def _make(self, unit, parent, proof, entry, depth, actual, packs):
        self._serial += 1
        return Frame(unit, parent, proof, entry, depth, actual, packs, self._serial)

    def root(self, u):
        if u.scope_id not in self.roots:
            p = self.w.units.get(u.parent_scope_id)
            parent = self.root(p) if p and p.scope_id in self.names else None
            frame = self._make(u, parent, Proof(), None, 0, {}, {})
            if p is not None and p.qualname in self.w.classes and _first(u):
                m = self.w.member(p.qualname, u.qualname.rsplit(".", 1)[-1])
                decl = self.function.get(u.qualname)
                if m and m.scope is u and decl and m.binding in ("method", "classmethod"):
                    kind = "instance" if m.binding == "method" else "class"
                    proof = Proof((_site(decl, "lexical-owner", p.qualname),), ("nominal-owner",))
                    frame.actual[_first(u)] = Value(
                        kind, p.qualname, proof, token=("nominal", p.qualname)
                    )
            self.roots[u.scope_id] = frame
        return self.roots[u.scope_id]

    def _trim(self, values):
        unique = {}
        for v in values:
            if len(v.proof.path) > self.lim.path:
                self.count["path_limit"] += 1
                continue
            key = _key(v)
            old = unique.get(key)
            if old is None or self._rank(v.proof) < self._rank(old.proof):
                unique[key] = v
            if len(unique) >= self.lim.alternatives:
                self.count["alternative_limit"] += 1
                break
        return tuple(unique.values())

    @staticmethod
    def _rank(proof):
        return len(proof.gaps), len(proof.path), proof.path

    def _actual(self, item, depth):
        if isinstance(item, Value):
            return (item,)
        if isinstance(item, Ref):
            return self.lookup(item.frame, item.name, item.at, depth)
        return ()

    def _single(self, unit, name):
        rows = self.w.binding.get((unit.scope_id, name), ())
        return rows[0] if len(rows) == 1 else None

    def _module(self, name):
        return name if name in self.mods else self.mod_alias.get(name.removeprefix("src."))

    def _import(self, frame, st, depth):
        mod = frame.unit.module_qualname
        label = st.module_qualname or ""
        if st.relative_level:
            skip = st.relative_level - int(mod in self.w.lens.packages)
            base = mod.split(".")
            if skip < 0 or skip >= len(base):
                return
            label = ".".join([*(base[:-skip] if skip else base), label]).strip(".")
        if st.imported_symbol:
            label = (label + "." + st.imported_symbol).strip(".")
        elif st.target_var == label.partition(".")[0]:
            label = st.target_var
        if not label:
            return
        evidence = _site(st, "import", label)
        module = self._module(label)
        if module:
            yield Value("module", module, Proof((evidence,)), token=(module,))
            return
        home, _, name = label.rpartition(".")
        module = self._module(home)
        if module:
            for v in self.lookup(self.root(self.mods[module]), name, None, depth - 1):
                yield v.then(evidence)
        elif label in ("functools", "abc", "builtins"):
            yield Value("stdlib", label, Proof((evidence,)), token=(label,))
        elif (
            label in self.primitives
            and label not in self.replaced_primitives
            and not self._module(label.partition(".")[0])
        ):
            yield Value("primitive", label, Proof((evidence,)), token=(label,))

    primitives = frozenset(
        (
            "functools.partial",
            "functools.wraps",
            "functools.update_wrapper",
            "abc.abstractmethod",
            "builtins.staticmethod",
            "builtins.classmethod",
            "builtins.getattr",
            "builtins.list",
            "builtins.set",
        )
    )

    def _pack(self, frame, name, at, kind, depth):
        if depth < 0:
            return None
        st = self._single(frame.unit, name)
        if not st:
            if self.w.binding.get((frame.unit.scope_id, name)):
                return None
            if name in frame.packs:
                sig = frame.unit.param_sig
                if name == (sig.vararg_name if kind == "*" else sig.kwarg_name):
                    return frame.packs[name]
            x = frame.actual.get(name)
            if isinstance(x, Ref):
                return self._pack(x.frame, x.name, x.at, kind, depth - 1)
            return None
        if st.stmt_id >= at:
            return None
        if isinstance(st, ir.IRCopyVar):
            return self._pack(frame, st.source, st.stmt_id, kind, depth - 1)
        if kind == "*" and isinstance(st, ir.IRLoadSubscr):
            bounds = self._single(frame.unit, st.index_var)
            if (
                isinstance(bounds, ir.IRAllocObj)
                and bounds.alloc_kind == "slice"
                and len(bounds.elem_vars) == 3
            ):
                items = tuple(self._single(frame.unit, name) for name in bounds.elem_vars)
                if all(
                    isinstance(x, ir.IRAssignConst) and type(x.lit_val) in (int, type(None))
                    for x in items
                ):
                    values = self._pack(frame, st.base_var, st.stmt_id, kind, depth - 1)
                    if values is not None and items[2].lit_val != 0:
                        return Args(args=values.args[slice(*(i.lit_val for i in items))])
        if isinstance(st, ir.IRAllocObj):
            if kind == "*" and st.alloc_kind in ("tuple", "list"):
                return Args(args=tuple(Ref(frame, v, st.stmt_id) for v in st.elem_vars))
            if kind == "**" and st.alloc_kind == "dict":
                keys = []
                for k, v in zip(st.key_vars, st.elem_vars):
                    key = self._single(frame.unit, k)
                    if not isinstance(key, ir.IRAssignConst) or not isinstance(key.lit_val, str):
                        return None
                    keys.append((key.lit_val, Ref(frame, v, st.stmt_id)))
                return Args(keys=tuple(keys))
        return None

    def _args(self, frame, st):
        args, keys = [], []
        star = dstar = False
        for n, unpack in st.pos_args:
            if not unpack:
                args.append(Ref(frame, n, st.stmt_id))
                continue
            p = self._pack(frame, n, st.stmt_id, "*", self.lim.depth)
            if p is None:
                known = self._known(Ref(frame, n, st.stmt_id), self.lim.depth)
                if known is not self._unknown and not isinstance(known, (str, Args)):
                    return None
                star = True
            else:
                args.extend(p.args)
        for k, n in st.kw_args:
            if k is not None:
                keys.append((k, Ref(frame, n, st.stmt_id)))
                continue
            p = self._pack(frame, n, st.stmt_id, "**", self.lim.depth)
            if p is None:
                known = self._known(Ref(frame, n, st.stmt_id), self.lim.depth)
                if known is not self._unknown and not isinstance(known, Args):
                    return None
                dstar = True
            else:
                keys.extend(p.keys)
        if len(keys) != len(dict(keys)) or len(args) + len(keys) > self.lim.arity:
            return None
        return Args(tuple(args), tuple(keys), star, dstar)

    def lookup(self, frame, name, at, depth):
        if depth < 0 or not name or frame is None:
            if depth < 0:
                self.count["depth_limit"] += 1
            return ()
        guard = frame.serial, name, at
        # The use site matters only for same-frame ordering and mutable fields.
        cache = guard, depth
        if cache in self.lookup_cache:
            return self.lookup_cache[cache]
        if guard in self.active:
            self.count["cycle"] += 1
            return ()
        self.active.add(guard)
        try:
            result = self._trim(self._lookup(frame, name, at, depth))
            self.lookup_cache[cache] = result
            return result
        finally:
            self.active.remove(guard)

    def _opposed(self, frame, row, at):
        if at is None:
            return False
        unit, use = self.w.layout[at]
        if unit is not frame.unit:
            return False
        mod = unit.module_qualname
        here = dict(self.conditions.get((mod, _span(use)), ()))
        return any(
            test in here and here[test] != value
            for test, value in self.conditions.get((mod, _span(row)), ())
        )

    def _loop_binding(self, frame, name, rows, at):
        """Keep only the loop target active at this use, never a different loop's variable."""
        if at is None:
            return None
        unit, use = self.w.layout[at]
        if unit is not frame.unit:
            return None
        loc = _span(use)
        mod = unit.module_qualname
        for span, target in reversed(self.loop_targets.get((mod, name), ())):
            if not (span[:2] <= loc[:2] and loc[2:] <= span[2:]):
                continue
            selected = [
                row for row in rows if _span(row) == target and isinstance(row, ir.IRCopyVar)
            ]
            if len(selected) != 1:
                continue
            chosen = selected[0]
            others = (row for row in rows if chosen.stmt_id < row.stmt_id <= at)
            if any(
                not self._opposed(frame, row, at) and self._branch(frame, row) is not False
                for row in others
            ):
                return None
            return chosen
        return None

    def _fallback_list(self, frame, name, rows, at):
        """Recognize a conditional empty-list allocation, never an arbitrary overwritten function."""
        if at is None:
            return None
        candidates = [
            row
            for row in rows
            if isinstance(row, ir.IRAllocObj)
            and row.alloc_kind == "list"
            and not row.elem_vars
            and row.stmt_id < at
        ]
        if len(candidates) != 1:
            return None
        chosen = candidates[0]
        if any(chosen.stmt_id < row.stmt_id < at for row in rows):
            return None
        if self._opposed(frame, chosen, at) or self._branch(frame, chosen) is False:
            return None
        for test, wanted in self.conditions.get((frame.unit.module_qualname, _span(chosen)), ()):
            if (
                wanted
                and isinstance(test, ast.Compare)
                and len(test.ops) == 1
                and isinstance(test.ops[0], ast.Is)
                and isinstance(test.left, ast.Name)
                and test.left.id == name
                and isinstance(test.comparators[0], ast.Constant)
                and test.comparators[0].value is None
            ):
                return chosen
        return None

    def _lookup(self, frame, name, at, depth):
        u = frame.unit
        key = u.scope_id, name
        rows = self.w.binding.get(key, ())
        if key in self.foreign_stores:
            self.count["foreign-write"] += 1
            return
        if name in self.names[u.scope_id]:
            alternatives = [
                row
                for row in rows
                if self._branch(frame, row) is not False and not self._opposed(frame, row, at)
            ]
            conditional = None
            if alternatives:
                writer = alternatives[0]
                if (
                    len(alternatives) == 1
                    and self._branch(frame, writer) is None
                    and isinstance(writer, ir.IRCallStmt)
                    and writer.func_var != name
                    and writer.pos_args == ((name, False),)
                    and not writer.kw_args
                    and at != writer.stmt_id
                ):
                    conditional = writer
                else:
                    self.count["rebound_formal"] += 1
                    return
            if name in frame.actual:
                for v in self._actual(frame.actual[name], depth - 1):
                    if conditional:
                        if v.kind != "fn":
                            continue
                        v = v.then(
                            _site(conditional, "unchanged-if-skipped", name),
                            issue="conditional-rebind",
                        )
                    if frame.entry is None:
                        yield v
                    else:
                        op = "formal" if v.kind == "fn" else "receiver"
                        role = "argument" if v.kind == "fn" else v.route
                        yield v.then(frame, Step(op, frame.entry, name), route=role)
            elif name in frame.packs:
                yield Value(
                    "pack", name, frame.proof, frame, (frame.serial, name), prefix=frame.packs[name]
                )
            return
        if key in self.declaration:
            st, stages = self.declaration[key]
            last = stages[-1] if stages else st
            if (at is not None and last.stmt_id >= at) or self._branch(frame, st) is False:
                return
            yield from self._function(frame, st, stages, depth)
            return
        if not rows:
            if name in u.free_vars:
                p = frame.parent
                while p and p.unit.kind.name != "MODULE":
                    if p.unit.kind.name != "CLASS" and name in p.unit.local_vars:
                        if name not in p.unit.cell_vars:
                            return
                        site = self.function.get(u.qualname)
                        if not site:
                            return
                        for v in self.lookup(p, name, None, depth - 1):
                            role = v.route
                            if v.kind == "fn":
                                role = (
                                    "wrapper-forward"
                                    if role == "argument"
                                    and any(step.operation == "apply" for step in p.proof.path)
                                    else "closure"
                                )
                            yield v.then(_site(site, "capture", name), route=role)
                        return
                    p = p.parent
                return
            if name in u.local_vars:
                return
            if u.kind.name != "MODULE":
                yield from self.lookup(
                    self.root(self.mods[u.module_qualname]), name, None, depth - 1
                )
                return
            label = "builtins." + name
            if label in self.primitives and label not in self.replaced_primitives:
                yield Value("primitive", label, Proof(), token=(label,))
            return
        issue = None
        if len(rows) != 1:
            st = self._loop_binding(frame, name, rows, at)
            if not st:
                st = self._fallback_list(frame, name, rows, at)
                issue = "conditional-list"
            if not st:
                self.count["ambiguous_binding"] += 1
                return
        else:
            st = rows[0]
        if (at is not None and st.stmt_id >= at) or self._branch(frame, st) is False:
            return
        if isinstance(st, ir.IRImportStmt):
            yield from self._import(frame, st, depth)
        elif isinstance(st, ir.IRClassDef) and not st.decorator_vars:
            c = self.w.units.get(st.child_scope_id)
            if c and self.w.classes.get(c.qualname) is c:
                yield Value(
                    "class",
                    c.qualname,
                    Proof((_site(st, "class", c.qualname),)),
                    frame,
                    ("class", c.qualname),
                )
        elif isinstance(st, ir.IRCopyVar) and not st.may_read_unbound:
            for v in self.lookup(frame, st.source, st.stmt_id, depth - 1):
                yield v.then(_site(st, "alias", name))
        elif isinstance(st, ir.IRLoadAttr):
            for base in self.lookup(frame, st.base_var, st.stmt_id, depth - 1):
                yield from self._attribute(frame, st, base, st.attr_name, depth - 1)
        elif isinstance(st, ir.IRLoadSubscr):
            index = self._single(u, st.index_var)
            if isinstance(index, ir.IRAssignConst) and type(index.lit_val) is int:
                for holder in self.lookup(frame, st.base_var, st.stmt_id, depth - 1):
                    if holder.kind not in ("tuple", "pack"):
                        continue
                    body = holder.prefix.args
                    if -len(body) <= index.lit_val < len(body):
                        for v in self._actual(body[index.lit_val], depth - 1):
                            role = holder.route or (
                                "argument" if holder.kind == "pack" else v.route
                            )
                            yield v.then(holder, _site(st, "index", index.lit_val), route=role)
        elif isinstance(st, ir.IRAllocObj) and st.alloc_kind in ("tuple", "list", "set"):
            body = Args(tuple(Ref(frame, v, st.stmt_id) for v in st.elem_vars))
            proof = Proof().chain(_site(st, "allocate", st.alloc_kind), issue=issue)
            yield Value(
                st.alloc_kind,
                st.alloc_kind,
                proof,
                frame,
                ("collection", frame.serial, st.stmt_id),
                prefix=body,
            )
        elif isinstance(st, ir.IRCallStmt):
            if st.stmt_id in self.sites:
                yield from self._call(frame, st, depth, returns=True)
            elif st.func_var == "$opaque_unpack" and len(st.pos_args) == 1:
                for v in self.lookup(frame, st.pos_args[0][0], st.stmt_id, depth - 1):
                    if v.kind == "tuple":
                        yield v.then(_site(st, "unpack", len(v.prefix.args)), issue="tuple-shape")
        elif (
            isinstance(st, ir_ops.IRUnaryOp)
            and st.op.name == "ITER_NEXT"
            and not st.is_async_iteration
        ):
            init = self._single(u, st.operand_var)
            if isinstance(init, ir_ops.IRUnaryOp) and init.op.name == "ITER_INIT":
                for col in self.lookup(frame, init.operand_var, init.stmt_id, depth - 1):
                    if col.kind not in ("list", "set"):
                        continue
                    for v in self._installed(frame, st, col, "[]"):
                        yield v.then(
                            col,
                            _site(init, "iterator", col.kind),
                            _site(st, "iterate", col.kind),
                            route="listeners",
                        )

    def _function(self, frame, st, stages, depth):
        fn = self.w.units[st.child_scope_id]
        raw = Value(
            "fn",
            fn.qualname,
            Proof((_site(st, "define", fn.qualname),)),
            frame,
            ("fn", frame.serial, st.stmt_id),
        )
        current = (raw,)
        for stage in stages:
            decorators = self.lookup(frame, stage.func_var, stage.stmt_id, depth - 1)
            values = []
            for decorator in decorators:
                for prior in current:
                    for value in self._apply(
                        frame,
                        stage,
                        decorator,
                        Args((prior,)),
                        depth - 1,
                        returns=True,
                        operation="apply",
                    ):
                        if value.kind == "fn":
                            tag = "apply" if decorator.kind == "fn" else "metadata-apply"
                            role = "decorated-name" if tag == "apply" else value.route
                            values.append(
                                value.then(
                                    prior, decorator, _site(stage, tag, decorator.name), route=role
                                )
                            )
            current = self._trim(values)
            if not current:
                self.count["unknown_decorator"] += 1
                return
        if stages:
            for result in current:
                if result.token != raw.token:
                    self._defer(result)
        yield from current

    def _member(self, base, key, st, depth):
        if depth < 0 or base.kind not in ("instance", "class"):
            return
        for cls in self.w.order(base.name):
            if key not in self.w.index.writes.get(cls, ()):
                continue
            owner = self.w.classes.get(cls)
            if owner is None or (owner.scope_id, key) not in self.declaration:
                return
            for fn in self.lookup(self.root(owner), key, None, depth):
                if fn.kind != "fn":
                    continue
                receiver = None
                if fn.descriptor == "classmethod":
                    receiver = Value("class", base.name, base.proof, token=("class", base.name))
                elif (
                    base.kind == "instance"
                    and fn.descriptor != "staticmethod"
                    and fn.receiver is None
                    and fn.token[0] != "partial"
                ):
                    receiver = base
                issue = None
                if cls != base.name and not self.w.lineage_ok(base.name):
                    issue = "conditional-mro"
                if any(
                    "__getattribute__" in self.w.index.writes.get(c, ())
                    for c in self.w.order(base.name)
                ):
                    issue = "custom-lookup"
                yield fn.then(
                    base,
                    _site(st, "member", cls + "." + key),
                    issue=issue,
                    receiver=receiver or fn.receiver,
                )
            return

    @staticmethod
    def _same_item(before, after):
        if isinstance(before, ast.Name) and isinstance(after, ast.Name):
            return before.id == after.id
        if isinstance(before, ast.Tuple) and isinstance(after, ast.Tuple):
            return len(before.elts) == len(after.elts) and all(
                isinstance(x, ast.Name) and isinstance(y, ast.Name) and x.id == y.id
                for x, y in zip(before.elts, after.elts, strict=True)
            )
        return False

    def _retains_records(self, owner, st):
        """Return filter witnesses only when each retained entry is copied unchanged."""

        def same_field(src):
            return (
                isinstance(src, ast.Attribute)
                and src.attr == st.attr_name
                and isinstance(src.value, ast.Name)
                and src.value.id == st.base_var
            )

        mod = owner.module_qualname
        value = self.retention.get((mod, _span(st)))
        if isinstance(value, ast.ListComp) and len(value.generators) == 1:
            loop = value.generators[0]
            if (
                same_field(loop.iter)
                and not loop.is_async
                and loop.ifs
                and not any(isinstance(g, ast.Constant) and not g.value for g in loop.ifs)
                and self._same_item(loop.target, value.elt)
            ):
                return (_site(st, "retention-filter", st.attr_name),)
            return None
        if not isinstance(value, ast.Name) or value.id != st.value_var:
            return None
        initial = self._single(owner, st.value_var)
        decl = self.function.get(owner.qualname)
        if (
            not decl
            or not isinstance(initial, ir.IRAllocObj)
            or initial.alloc_kind != "list"
            or initial.elem_vars
            or initial.stmt_id >= st.stmt_id
        ):
            return None
        func = self.locations[mod, _span(decl)]
        loads = {
            n
            for n in ast.walk(func)
            if isinstance(n, ast.Name) and n.id == value.id and isinstance(n.ctx, ast.Load)
        }
        loads.discard(value)
        calls = {_span(c): c for c in self.calls[owner.scope_id]}
        steps = [_site(initial, "allocate", "list")]
        for loop in ast.walk(func):
            if not isinstance(loop, ast.For) or not same_field(loop.iter):
                continue
            names = {n.id for n in ast.walk(loop.target) if isinstance(n, ast.Name)}
            if any(
                isinstance(n, ast.Name) and n.id in names and isinstance(n.ctx, ast.Store)
                for statement in loop.body
                for n in ast.walk(statement)
            ):
                continue
            for statement in loop.body:
                for n in ast.walk(statement):
                    if not (
                        isinstance(n, ast.Call)
                        and isinstance(n.func, ast.Attribute)
                        and n.func.attr == "append"
                        and n.func.value in loads
                        and len(n.args) == 1
                        and not n.keywords
                        and self._same_item(loop.target, n.args[0])
                    ):
                        continue
                    call = calls.get(_span(n))
                    if not call or not initial.stmt_id < call.stmt_id < st.stmt_id:
                        return None
                    if any(
                        isinstance(g, ast.Constant) and bool(g.value) != wanted
                        for g, wanted in self.conditions.get((mod, _span(n)), ())
                    ):
                        return None
                    steps.append(_site(call, "retain-append", st.attr_name))
                    loads.remove(n.func.value)
        if loads or len(steps) < 2:
            return None
        return (*steps, _site(st, "retention-filter", st.attr_name))

    def _attribute(self, frame, st, base, key, depth):
        if depth < 0:
            return
        if base.kind == "stdlib":
            label = base.name + "." + key
            if label in self.primitives and label not in self.replaced_primitives:
                yield Value(
                    "primitive",
                    label,
                    base.proof.chain(_site(st, "resolve", label)),
                    token=(label,),
                )
            return
        if base.kind == "module":
            sub = self._module(base.name + "." + key)
            if sub:
                yield Value("module", sub, base.proof.chain(_site(st, "module", sub)), token=(sub,))
            else:
                for v in self.lookup(self.root(self.mods[base.name]), key, None, depth):
                    yield v.then(base, _site(st, "resolve", key))
            return
        if base.kind == "fn":
            if isinstance(st, ir.IRLoadAttr):
                base = self._attached(frame, st.base_var, base, st, depth)
            v = dict(base.attrs).get(key)
            if v:
                op = "wrapped-read" if key == "__wrapped__" else "installed-read"
                role = "wrapped" if key == "__wrapped__" else "installed"
                yield v.then(base, _site(st, op, key), route=role)
            return
        if base.kind not in ("class", "instance"):
            return
        if any((c, key) in self.mutated_classes for c in self.w.order(base.name)):
            return
        if base.kind == "instance":
            stored = tuple(self._installed(frame, st, base, key))
            if stored:
                for v in stored:
                    role = "installed" if v.kind == "fn" else v.route
                    yield v.then(
                        base,
                        _site(st, "installed-read" if v.kind == "fn" else "field", key),
                        route=role,
                    )
                return
            # A literal receiver-owned collection in __init__ is allocation-specific.
            # A nominal method frame never shares its collection with a real allocation.
            declared = [
                (owner, write)
                for c in self.w.order(base.name)
                for owner, write in self.fields.get((c, key), ())
            ]
            initial = [(u, s) for u, s in declared if u.qualname.endswith(".__init__")]
            if len(initial) == 1:
                init, write = initial[0]
                source = self._single(init, write.value_var)
                others = [(u, s) for u, s in declared if s is not write]
                filters = tuple(self._retains_records(u, s) for u, s in others)
                if (
                    isinstance(source, ir.IRAllocObj)
                    and source.alloc_kind in ("list", "set")
                    and not source.elem_vars
                    and all(filters)
                ):
                    token = "field", base.token, source.stmt_id
                    proof = base.proof.chain(
                        _site(source, "allocate", source.alloc_kind),
                        _site(write, "store", key),
                        _site(st, "field", key),
                    )
                    for evidence in filters:
                        proof = proof.chain(*evidence, issue="survives-filter")
                    yield Value(source.alloc_kind, source.alloc_kind, proof, token=token)
                    return
        yield from self._member(base, key, st, depth)

    def _attached(self, frame, name, value, site, depth):
        """Replay explicit attributes on a single, returned wrapper variable."""
        writes = [
            st
            for st in self.stores[frame.unit.scope_id]
            if st.base_var == name and st.stmt_id < site.stmt_id
        ]
        attrs = dict(value.attrs)
        for st in writes:
            if len(self.mutations[frame.unit.scope_id, name, st.attr_name]) != 1:
                attrs.pop(st.attr_name, None)
                continue
            branch = self._branch(frame, st)
            if branch is False:
                continue
            source = self.lookup(frame, st.value_var, st.stmt_id, depth - 1)
            if len(source) == 1 and source[0].kind == "fn":
                attrs[st.attr_name] = source[0].then(
                    _site(st, "attach", st.attr_name),
                    issue="conditional-attach" if branch is None else None,
                )
            else:
                attrs.pop(st.attr_name, None)
        mutated = any(st.attr_name == "__wrapped__" for st in writes)
        for st in self.calls[frame.unit.scope_id]:
            if (
                st.stmt_id >= site.stmt_id
                or len(st.pos_args) < 2
                or st.pos_args[0] != (name, False)
                or st.pos_args[1][1]
            ):
                continue
            targets = self.lookup(frame, st.func_var, st.stmt_id, depth - 1)
            if (
                len(targets) == 1
                and targets[0].kind == "primitive"
                and targets[0].name == "functools.update_wrapper"
            ):
                branch = self._branch(frame, st)
                if branch is False:
                    continue
                args = self._args(frame, st)
                if mutated or not args or args.star or args.dstar or len(args.args) > 4:
                    attrs.pop("__wrapped__", None)
                    continue
                allowed = ("wrapper", "wrapped", "assigned", "updated")
                if set(dict(args.keys)) - set(allowed[len(args.args) :]):
                    attrs.pop("__wrapped__", None)
                    continue
                source = self.lookup(frame, st.pos_args[1][0], st.stmt_id, depth - 1)
                if len(source) == 1 and source[0].kind == "fn":
                    attrs["__wrapped__"] = source[0].then(
                        targets[0],
                        _site(st, "metadata", "__wrapped__"),
                        issue="conditional-attach" if branch is None else None,
                    )
                else:
                    attrs.pop("__wrapped__", None)
                mutated = True
        return replace(value, attrs=tuple(attrs.items()))

    def _primitive(self, frame, st, v, args, depth):
        if args.star or args.dstar:
            return
        label = v.name
        pos = args.args
        keys = dict(args.keys)
        if label in ("builtins.list", "builtins.set") and not pos and not keys:
            kind = label.rsplit(".", 1)[-1]
            yield Value(
                kind,
                kind,
                v.proof.chain(_site(st, "allocate", label)),
                frame,
                ("collection", frame.serial, st.stmt_id),
            )
        elif label == "builtins.getattr" and len(pos) == 2 and not keys:
            if isinstance(pos[1], Ref):
                s = self._single(pos[1].frame.unit, pos[1].name)
                if isinstance(s, ir.IRAssignConst) and isinstance(s.lit_val, str):
                    for base in self._actual(pos[0], depth - 1):
                        yield from self._attribute(frame, st, base, s.lit_val, depth - 1)
        elif label == "functools.partial" and pos:
            for target in self._actual(pos[0], depth - 1):
                if target.kind == "fn":
                    prefix = target.prefix.extend(Args(pos[1:], args.keys))
                    if len(prefix.args) + len(prefix.keys) > self.lim.arity:
                        continue
                    token = ("partial", frame.serial, st.stmt_id, target.token)
                    yield target.then(
                        v,
                        _site(st, "partial", target.name),
                        prefix=prefix,
                        token=token,
                        attrs=(("func", target),),
                        route="partial",
                    )
        elif label == "functools.wraps" and v.kind == "primitive":
            if (
                len(pos) > 3
                or not set(keys) <= {"wrapped", "assigned", "updated"}
                or set(keys) & set(("wrapped", "assigned", "updated")[: len(pos)])
            ):
                return
            wrapped = pos[0] if pos else keys.get("wrapped")
            for x in self._actual(wrapped, depth - 1):
                if x.kind == "fn":
                    yield Value(
                        "metadata",
                        label,
                        v.proof.chain(x, _site(st, "wraps", x.name)),
                        token=("metadata", x.token),
                        attrs=(("__wrapped__", x),),
                    )
        elif label == "functools.update_wrapper" or v.kind == "metadata":
            allowed = ("wrapper", "wrapped", "assigned", "updated")
            if len(pos) > 4 or set(keys) - set(allowed) or set(keys) & set(allowed[: len(pos)]):
                return
            if v.kind == "metadata" and (len(pos) != 1 or keys):
                return
            source = (
                dict(v.attrs).get("__wrapped__")
                if v.kind == "metadata"
                else (pos[1] if len(pos) > 1 else keys.get("wrapped"))
            )
            dest = pos[0] if pos else keys.get("wrapper")
            for wrapper in self._actual(dest, depth - 1):
                for wrapped in self._actual(source, depth - 1):
                    if wrapper.kind == wrapped.kind == "fn" and wrapper.token != wrapped.token:
                        attrs = dict(wrapper.attrs)
                        attrs["__wrapped__"] = wrapped
                        yield wrapper.then(
                            v,
                            wrapped,
                            _site(st, "metadata", "__wrapped__"),
                            attrs=tuple(attrs.items()),
                        )
        elif (
            label in ("builtins.staticmethod", "builtins.classmethod", "abc.abstractmethod")
            and len(pos) == 1
            and not keys
        ):
            for x in self._actual(pos[0], depth - 1):
                if x.kind == "fn":
                    role = (
                        label.rsplit(".", 1)[1] if label.startswith("builtins.") else x.descriptor
                    )
                    yield x.then(v, _site(st, "descriptor", label), descriptor=role)

    @staticmethod
    def _identity(arg):
        if isinstance(arg, Value):
            return _key(arg)
        return arg.frame.serial, arg.name, arg.at

    def _frame(self, caller, st, fn, params, operation):
        unit = self.fun[fn.name]
        decl = self.function[fn.name]
        signature = (
            caller.serial,
            st.stmt_id,
            _key(fn),
            operation,
            tuple(self._identity(v) for v in params.args),
            tuple((k, self._identity(v)) for k, v in params.keys),
        )
        if signature in self.frames:
            return self.frames[signature]
        self.count["native_binds"] += 1
        bound = _binder(unit, params, fn.home, decl.stmt_id)
        if bound is None:
            self.count["rejected_arity"] += 1
            self.frames[signature] = None
            return None
        proof = caller.proof.chain(
            fn,
            _site(st, operation, fn.name),
            issue="empty-unpack" if operation == "assume-empty" else None,
        )
        if len(proof.path) > self.lim.path:
            self.count["path_limit"] += 1
            return None
        child = self._make(unit, fn.home, proof, st.stmt_id, caller.depth + 1, *bound)
        self.traces[child.serial] = (
            *self.traces.get(caller.serial, ()),
            (caller.serial, st.stmt_id),
        )
        self.frames[signature] = child
        return child

    def _defer(self, fn):
        if (
            fn.kind == "fn"
            and fn.home
            and fn.home.unit.kind.name == "FUNCTION"
            and self.fun[fn.name].free_vars
        ):
            self.dormant[_key(fn)] = fn

    def _enqueue(self, frame):
        if frame.serial in self.queued:
            return
        if frame.depth > self.lim.activation:
            self.count["activation_limit"] += 1
            return
        scope = frame.unit.scope_id
        if frame.entry is not None and self.bodies[scope] >= self.lim.contexts:
            self.count["context_limit"] += 1
            return
        if frame.entry is not None:
            self.bodies[scope] += 1
        self.queued.add(frame.serial)
        self.pending.append(frame)

    def _interesting(self, child, fn, depth):
        uid = child.unit.scope_id
        if uid in self.indirect:
            for values in child.packs.values():
                if any(x.kind == "fn" for arg in values.args for x in self._actual(arg, depth - 1)):
                    return True
            if uid in self.listener_units:
                self.readers[child.serial] = child, fn.receiver, ()
        if fn.home.unit.kind.name == "FUNCTION" and child.unit.free_vars:
            return True
        if fn.receiver and fn.receiver.kind == "instance":
            fields = self.field_reads[uid]
            if (
                uid not in self.listener_units
                and fields
                and any(
                    (cls, k) in self.fields or (fn.receiver.token, k) in self.installs
                    for cls in self.w.order(fn.receiver.name)
                    for k in fields
                )
            ):
                self.readers[child.serial] = (child, fn.receiver, fields)
        for key in sorted(self.callback_params[uid]):
            if key not in child.actual:
                continue
            source = child.actual[key]
            if any(v.kind == "fn" for v in self._actual(source, depth - 1)):
                return True
        return False

    def _emit(self, caller, st, fn, proof):
        if st.stmt_id not in self.sites:
            return
        family = fn.route
        if not family:
            return
        if caller.unit.kind.name == "FUNCTION" and caller.unit.qualname not in self.function:
            return
        if self.fun[fn.name].module_qualname not in self.mods:
            return
        branch = self._branch(caller, st)
        if branch is False:
            return
        proof = proof.chain(
            _site(st, "call", fn.name), issue="call-branch" if branch is None else None
        )
        if len(proof.path) > self.lim.path:
            self.count["path_limit"] += 1
            return
        level = "structural" if proof.gaps else "provenance"
        row = Candidate(
            caller.unit.qualname,
            fn.name,
            _span(st),
            st.stmt_id,
            family,
            level,
            proof.path,
            proof.gaps,
        )
        key = row.caller, row.target, row.span, row.statement
        old = self.output.get(key)
        if old is None or self._rank(proof) < self._rank(Proof(old.path, old.gaps)):
            self.output[key] = row

    def _class(self, frame, st, cls, args, depth):
        if args.star or args.dstar:
            return
        if any("__new__" in self.w.index.writes.get(c, ()) for c in self.w.order(cls.name)):
            self.count["custom_new"] += 1
            return
        issue = None if self.w.lineage_ok(cls.name) else "conditional-mro"
        instance = Value(
            "instance",
            cls.name,
            cls.proof.chain(_site(st, "new", cls.name), issue=issue),
            frame,
            ("instance", frame.serial, st.stmt_id, cls.name),
        )
        init = tuple(self._member(instance, "__init__", st, depth - 1))
        if not init:
            if (
                args.args
                or args.keys
                or any("__init__" in self.w.index.writes.get(c, ()) for c in self.w.order(cls.name))
            ):
                return
            yield instance
            return
        if len(init) != 1 or not init[0].receiver:
            return
        method = init[0]
        if method.descriptor or method.prefix != Args():
            return
        params = Args((instance, *args.args), args.keys)
        child = self._frame(frame, st, method, params, "construct")
        if child is None:
            return
        if self._interesting(child, method, depth):
            self._enqueue(child)
        yield instance.then(child)

    def _apply(self, caller, st, fn, args, depth, *, returns, operation="bind"):
        if depth < 0:
            return
        if fn.kind == "class":
            for instance in self._class(caller, st, fn, args, depth):
                if returns:
                    yield instance
            return
        if fn.kind in ("metadata", "primitive"):
            if returns:
                yield from self._primitive(caller, st, fn, args, depth)
            return
        if fn.kind != "fn" or fn.name not in self.function:
            return
        decl = self.function[fn.name]
        unit = self.fun[fn.name]
        if decl.is_async or decl.is_generator:
            self.count["deferred_execution"] += 1
            return
        if fn.receiver is not None and fn.token[0] != "partial":
            self.activated.add(("fn", fn.name, fn.token, ()))
        self.activated.add(_key(fn))
        params = fn.prefix.extend(args)
        if fn.receiver is not None:
            params = replace(params, args=(fn.receiver, *params.args))
        if len(params.args) + len(params.keys) > self.lim.arity:
            return
        if params.star or params.dstar:
            if _partial_possible(unit.param_sig, params):
                self._emit(
                    caller,
                    st,
                    fn,
                    caller.proof.chain(fn, _site(st, "open-bind", fn.name), issue="unknown-unpack"),
                )
            else:
                self.count["rejected_open_arity"] += 1
                return
            # Propagate only the named, explicit operands in this conditional branch.
            # The child has no authority to establish a normal return or a closure.
            params = replace(params, star=False, dstar=False)
            operation = "assume-empty"
        child = self._frame(caller, st, fn, params, operation)
        if child is None:
            return
        if operation == "bind":
            self._emit(caller, st, fn, child.proof)
        if operation == "apply" or self._interesting(child, fn, depth):
            self._enqueue(child)
        if not returns or caller.depth >= self.lim.activation:
            return
        choices = [(r, self._branch(child, r)) for r in self.returns[unit.scope_id]]
        choices = [(r, b) for r, b in choices if b is not False]
        for r, branch in choices[: self.lim.alternatives]:
            issue = "return-branch" if len(choices) > 1 or branch is None else None
            for v in self.lookup(child, r.value_var, r.stmt_id, depth - 1):
                if v.kind == "fn":
                    v = self._attached(child, r.value_var, v, r, depth - 1)
                role = "returned" if v.kind == "fn" and v.route != "partial" else v.route
                out = v.then(child, _site(r, "return", fn.name), issue=issue, route=role)
                if out.kind == "fn":
                    self._defer(out)
                yield out

    def _call(self, frame, st, depth, *, returns):
        if self._branch(frame, st) is False:
            return
        args = self._args(frame, st)
        if args is None:
            self.count["bad_arguments"] += 1
            return
        for fn in self.lookup(frame, st.func_var, st.stmt_id, depth - 1):
            yield from self._apply(frame, st, fn, args, depth, returns=returns)

    def _trace(self, frame, st):
        return (*self.traces.get(frame.serial, ()), (frame.serial, st.stmt_id))

    def _installed(self, frame, st, base, key):
        address = base.token, key
        if address in self.disabled:
            return
        current = dict(self._trace(frame, st))
        for trace, v in self.installs.get(address, {}).values():
            common = [
                (when, current[i]) for i, when in trace if i in current and current[i] != when
            ]
            if common and common[-1][0] > common[-1][1]:
                continue
            if not common:
                yield v.then(issue="registration-order")
            else:
                yield v

    def _install(self, frame, st, owner, key, value):
        address = owner.token, key
        if not owner.token or address in self.disabled:
            return
        registry = self.installs[address]
        if key != "[]" and registry and any(_key(v) != _key(value) for _, v in registry.values()):
            self.disabled.add(address)
            self.count["overwritten"] += 1
            return
        if len(registry) >= self.lim.contexts:
            self.count["install_limit"] += 1
            return
        tag = "append" if key == "[]" else "install"
        branch = self._branch(frame, st)
        if branch is False:
            return
        recorded = value.then(
            owner, frame, _site(st, tag, key), issue="install-branch" if branch is None else None
        )
        if len(recorded.proof.path) > self.lim.path:
            return
        identity = frame.serial, st.stmt_id, _key(value)
        if identity not in registry:
            registry[identity] = self._trace(frame, st), recorded
            self.count["installations"] += 1

    def _store(self, frame, st):
        uid = frame.unit.scope_id
        if len(self.mutations[uid, st.base_var, st.attr_name]) != 1:
            self.count["competing_writes"] += 1
            return
        depth = self.lim.depth
        vals = self.lookup(frame, st.value_var, st.stmt_id, depth)
        known = len(vals) == 1 and vals[0].kind == "fn"
        if not known and st.attr_name not in self.called_fields:
            return
        if self._branch(frame, st) is False:
            return
        for owner in self.lookup(frame, st.base_var, st.stmt_id, depth):
            if owner.kind == "class":
                self.mutated_classes.add((owner.name, st.attr_name))
                continue
            if owner.kind != "instance":
                continue
            if not known:
                self.disabled.add((owner.token, st.attr_name))
                continue
            if any(
                st.attr_name in self.w.index.writes.get(c, ()) for c in self.w.order(owner.name)
            ):
                continue
            writers = [
                p for c in self.w.order(owner.name) for p in self.fields.get((c, st.attr_name), ())
            ]
            if len(writers) > 1:
                self.count["competing_writes"] += 1
                continue
            value = vals[0]
            if any(
                "__setattr__" in self.w.index.writes.get(c, ()) for c in self.w.order(owner.name)
            ):
                value = value.then(issue="custom-store")
            self._install(frame, st, owner, st.attr_name, value)

    def _append(self, frame, st):
        method = self._single(frame.unit, st.func_var)
        if not isinstance(method, ir.IRLoadAttr):
            return
        if method.attr_name not in ("append", "add", "remove", "discard", "clear", "pop"):
            return
        depth = self.lim.depth
        for owner in self.lookup(frame, method.base_var, method.stmt_id, depth):
            if owner.kind not in ("list", "set"):
                continue
            if method.attr_name in ("remove", "discard", "clear", "pop"):
                self.disabled.add((owner.token, "[]"))
                continue
            if (owner.kind, method.attr_name) not in (("list", "append"), ("set", "add")):
                continue
            if st.kw_args or len(st.pos_args) != 1 or st.pos_args[0][1]:
                continue
            for value in self.lookup(frame, st.pos_args[0][0], st.stmt_id, depth):
                if value.kind == "fn" or (
                    value.kind == "tuple"
                    and any(
                        x.kind == "fn"
                        for ref in value.prefix.args
                        for x in self._actual(ref, depth - 1)
                    )
                ):
                    self._install(frame, st, owner, "[]", value)

    def _visit(self, frame):
        unit = frame.unit
        uid = unit.scope_id
        self.scanned[frame.serial] = frame
        for st in unit.stmts:
            if st.stmt_id in unit.compiler_only_dispatch_ids:
                continue
            if st.stmt_id in self.sites:
                self._append(frame, st)
                for _ in self._call(frame, st, self.lim.depth, returns=False):
                    pass
            elif isinstance(st, ir.IRFuncDef) and st.decorator_vars:
                self.lookup(frame, st.target_var, None, self.lim.depth)
            elif isinstance(st, ir.IRStoreAttr) and st in self.stores[uid]:
                self._store(frame, st)

    def _readable(self, owner, keys):
        if not keys:
            return any(
                k == "[]" and (owner is None or tok[:2] == ("field", owner.token))
                for tok, k in self.installs
            )
        for key in keys:
            if (owner.token, key) in self.installs:
                return True
            for cls in self.w.order(owner.name):
                for init, st in self.fields.get((cls, key), ()):
                    value = self._single(init, st.value_var)
                    if isinstance(value, ir.IRAllocObj):
                        token = "field", owner.token, value.stmt_id
                        if (token, "[]") in self.installs:
                            return True
        return False

    def _drain(self):
        # Schedule only activated channel readers. A new reader does not require a
        # replay of every root. Separate replays handle newly discovered stores.
        while self.pending:
            while self.pending:
                self._visit(self.pending.popleft())
            for child, receiver, keys in tuple(self.readers.values()):
                if child.serial not in self.queued and self._readable(receiver, keys):
                    self._enqueue(child)

    def run(self):
        for uid in sorted(self.names):
            u = self.w.units[uid]
            p = self.w.units.get(u.parent_scope_id)
            if p and p.kind.name == "FUNCTION":
                continue
            if u.kind.name == "FUNCTION" and u.qualname not in self.function:
                continue
            if (
                self.calls[uid]
                or self.stores[uid]
                or any(isinstance(st, ir.IRFuncDef) and st.decorator_vars for st in u.stmts)
            ):
                self._enqueue(self.root(u))
        self._drain()
        for k, fn in tuple(self.dormant.items()):
            if k in self.activated:
                continue
            unit = self.fun[fn.name]
            proof = fn.proof.chain(issue="missing-invocation")
            child = self._make(unit, fn.home, proof, None, fn.home.depth + 1, {}, {})
            self._enqueue(child)
        for _ in range(self.lim.rounds):
            if not self.pending and not self.installs and not self.mutated_classes:
                break
            before = self.count["installations"], len(self.disabled), len(self.mutated_classes)
            self.lookup_cache.clear()
            self.output.clear()
            self.pending.extend(self.scanned.values())
            self._drain()
            after = self.count["installations"], len(self.disabled), len(self.mutated_classes)
            self.count["replays"] += 1
            if not self.pending and before == after:
                break
        else:
            # Do not publish a path through a changing installation snapshot.
            self.count["round_limit"] += 1
            self.output = {
                k: v
                for k, v in self.output.items()
                if not any(s.operation in ("install", "append") for s in v.path)
            }
        self.count.update(
            frames=self._serial,
            visited=len(self.scanned),
            rows=len(self.output),
            delayed=len(self.dormant),
        )
        return tuple(sorted(self.output.values()))


def scan(world, limits=Limits()):
    """Return conditional paths. 'provenance' is still open source support."""
    return Relay(world, limits).run()
