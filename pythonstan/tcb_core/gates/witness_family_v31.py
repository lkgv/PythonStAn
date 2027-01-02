"""Signed class alternatives at a direct first-formal or super call.

A menu is only a finite domain of conditional proposals. Recompute it from the
current world at admission. A vote can never construct a receiver or close a
port. Even a compatible forwarding shape is not a runtime argument receipt.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import _c3

_MAX_DESCENDANTS = 256
_MAX_MENU = 48
_FORBID = frozenset(
    (
        "__new__",
        "__getattribute__",
        "__getattr__",
        "__setattr__",
        "__delattr__",
        "__set_name__",
        "__class__",
        "__class_getitem__",
        "__init_subclass__",
        "__get__",
        "__set__",
        "__delete__",
    )
)


def norm(q):
    return q.removeprefix("src.")


@dataclass(frozen=True, slots=True)
class Site:
    host: object
    call: object
    formal: str
    owner: str
    pivot: str | None
    label: str
    packed: bool

    @property
    def key(self):
        return norm(self.host.qualname), _span(self.call)


@dataclass(frozen=True, slots=True)
class Alternative:
    cls: str
    member: object
    aliases: int
    support: int
    shape: tuple


def _first(u):
    if not u.param_sig:
        return
    names = (*u.param_sig.posonly_params, *u.param_sig.pos_or_kw_params)
    return names[0] if names else None


def _host(w, u):
    if u.kind is not ir.ScopeKind.FUNCTION or not (raw := _first(u)):
        return
    p = w.units.get(u.parent_scope_id)
    if not p or p.kind is not ir.ScopeKind.CLASS or p.qualname not in w.classes:
        return
    if u.qualname in w.lens.ambiguous or len(w.keys[u.qualname]) != 1:
        return
    if w.binding.get((u.scope_id, raw)):
        return
    fn = w.lens.defs.get(u.qualname)
    if not fn or not isinstance(fn.node, ast.FunctionDef):
        return
    method = w.member(p.qualname, u.qualname.rpartition(".")[2])
    if not method or method.scope is not u or method.binding not in ("method", "property"):
        return
    nodes = defaultdict(list)
    for n in ast.walk(fn.node):
        if isinstance(n, ast.Call):
            nodes[_span(n)].append(n)
        if isinstance(n, ast.Name) and n.id == raw and not isinstance(n.ctx, ast.Load):
            return
    return raw, p.qualname, nodes


def _pivot(w, u, expr, owner, raw):
    if not isinstance(expr, ast.Call) or expr.keywords:
        return
    if not isinstance(expr.func, ast.Name) or expr.func.id != "super":
        return
    if "super" in u.local_vars or "super" in w.lens.imports.get(u.module_qualname, {}):
        return
    mod = w.keys.get(u.module_qualname, ())
    if len(mod) != 1 or w.binding.get((mod[0].scope_id, "super")):
        return
    if not expr.args:
        return owner
    if len(expr.args) != 2 or not isinstance(expr.args[1], ast.Name) or expr.args[1].id != raw:
        return
    return w.symbol(u.module_qualname, expr.args[0], w.classes)


def _site(w, u, st, host):
    if not isinstance(st, ir.IRCallStmt) or st.stmt_id in u.compiler_only_dispatch_ids:
        return
    raw, owner, nodes = host
    calls = nodes.get(_span(st), ())
    if len(calls) != 1 or not isinstance(calls[0].func, ast.Attribute):
        return
    f = calls[0].func
    if f.attr in _FORBID:
        return
    load = w.single(u, st.func_var)
    if not isinstance(load, ir.IRLoadAttr) or load.attr_name != f.attr or _span(load) != _span(f):
        return
    if isinstance(f.value, ast.Name) and f.value.id == raw and load.base_var == raw:
        pivot = None
    else:
        pivot = _pivot(w, u, f.value, owner, raw)
        if not pivot:
            return
        proxy = w.single(u, load.base_var)
        if (
            not isinstance(proxy, ir.IRCallStmt)
            or proxy.func_var != "super"
            or _span(proxy) != _span(f.value)
        ):
            return
    return Site(u, st, raw, owner, pivot, f.attr, arguments(st) is None)


def _unique(names):
    index = {}
    for q in names:
        key = norm(q)
        index[key] = q if key not in index else None
    return index


class Lineage:
    """Local C3 over normalized, signed package names, never a closure proof.

    Opaque bases remain as distinct leaves in a conditional MRO. A candidate
    can target only a direct method declaration from a known class. The global
    `World.lineage_ok` bit and all native class graphs are left unchanged.
    """

    def __init__(self, world, allow):
        self.w = world
        self.classes = _unique(world.classes)
        self.mods = _unique(world.lens.modules)
        self.allow = allow
        self.cached = {}
        self.lookup = {}

    def expanded(self, mod, node):
        if isinstance(node, ast.Name):
            raw = node.id
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            raw = node.value.id + "." + node.attr
        else:
            return None
        first, _, rest = raw.partition(".")
        names = self.w.lens.imports.get(mod, {})
        target = norm(names.get(first, mod + "." + first))
        if rest:
            target += "." + rest
        seen = set()
        for _ in range(8):
            if target in seen:
                return None
            seen.add(target)
            if target in self.classes:
                return self.classes.get(target)
            path, _, name = target.rpartition(".")
            owner = self.mods.get(path)
            if not owner:
                return None
            alias = self.w.lens.imports.get(owner, {}).get(name)
            if not alias:
                return None
            target = norm(alias)

    def order(self, c, trail=()):
        if c in self.cached:
            return self.cached[c]
        if c in trail or len(trail) >= 32 or not self.allow(c):
            return ()
        if self.classes.get(norm(c)) != c:
            return ()
        seq = self._plan(c, trail)
        self.cached[c] = seq
        return seq

    def _plan(self, c, trail):
        node = self.w.lens.classes[c]
        mod = self.w.classes[c].module_qualname
        bases = []
        ancestors = []
        for i, n in enumerate(node.bases):
            b = self.expanded(mod, n)
            if b is None and isinstance(n, ast.Name) and n.id == "object":
                continue
            if b is None:
                b = f"?!{c}:{i}"
                parent = (b,)
            else:
                parent = self.order(b, (*trail, c))
            if not parent or b in bases:
                return ()
            bases.append(b)
            ancestors.append(parent)
        seq = _c3(bases, ancestors)
        if bases and not seq:
            return ()
        return (c, *seq)

    def local_order(self, c):
        return tuple(x for x in self.order(c) if x in self.w.classes)

    def member(self, c, name, after=None):
        key = c, name, after
        if key not in self.lookup:
            self.lookup[key] = self._member(c, name, after)
        return self.lookup[key]

    def _member(self, c, name, after):
        order = self.local_order(c)
        if after:
            if after not in order:
                return
            order = order[order.index(after) + 1 :]
        for b in order:
            if name not in self.w.index.writes.get(b, ()):
                continue
            m = self.w.member(b, name)
            if not m or m.scope.parent_scope_id != self.w.classes[b].scope_id:
                return
            return m


def _method(chain, site, c):
    seq = chain.local_order(c)
    if site.owner not in seq or (site.pivot and site.pivot not in seq):
        return
    if c != site.owner and not site.host.qualname.endswith(".__init__"):
        host = chain.member(c, site.host.qualname.rpartition(".")[2])
        if not host or host.scope is not site.host:
            return
    return chain.member(c, site.label, site.pivot)


def _forward(site, target):
    """A finite conditional *shape* witness for literal forwarding only.

    Placeholder cells have no value identity and are never transferred. A model
    direction here cannot be turned into an exact call by the caller.
    """
    u = site.host
    sig = u.param_sig
    st = site.call
    stars = [name for name, star in st.pos_args if star]
    maps = [name for k, name in st.kw_args if k is None]
    if stars and stars != [sig.vararg_name]:
        return
    if maps and maps != [sig.kwarg_name]:
        return
    ts = target.scope.param_sig
    if not ts:
        return
    pos = (*ts.posonly_params, *ts.pos_or_kw_params)
    fixed = [name for name, star in st.pos_args if not star]
    named = [(k, name) for k, name in st.kw_args if k is not None]
    used = {k for k, _ in named}
    available = set(sig.pos_or_kw_params) | set(sig.kwonly_params)
    default = {k for k, _ in ts.default_init_vars}
    implicit = int(target.binding != "staticmethod")
    lo = max(0, len(ts.posonly_params) - implicit - len(fixed))
    if lo and not stars:
        lo = 0
    hi = min(16, max(0, len(pos) - implicit - len(fixed))) if stars else 0
    for extra in range(lo, hi + 1):
        bound = set(pos[: len(fixed) + implicit + extra])
        missing = set((*pos, *ts.kwonly_params)) - bound - used - default
        if missing and (not maps or missing & available or missing & set(ts.posonly_params)):
            continue
        yield (
            tuple([*fixed, *([None] * extra)]),
            tuple([*named, *((key, None) for key in sorted(missing))]),
        )


def _shape(site, target, meter):
    shapes = _forward(site, target) if site.packed else (arguments(site.call),)
    for args in shapes:
        meter["binder_attempts"] += 1
        if bind(target, site.call, None, args, bound=target.binding != "staticmethod") is not None:
            return args
        meter["binder_rejected"] += 1


def _trusted_class(world, ev, site, c):
    place = var(site.host.scope_id, site.formal)
    if place in ev.known and not any(item[2] == c for item in ev.anchors.get(place, ())):
        return False
    return c in world.classes


class Domain:
    def __init__(self, world, evidence, *, allow=None):
        self.world = world
        self.ev = evidence
        # The unfiltered domain accepts every nonempty qualified name.
        self.allow = bool if allow is None else allow
        self.count = Counter()
        self.chain = Lineage(world, self.allow)
        self.desc = defaultdict(list)
        self.support = Counter()
        for c in sorted(world.classes):
            if not self.allow(c):
                continue
            for b in self.chain.local_order(c):
                self.desc[b].append(c)
        for site, q in evidence.exact:
            if q not in world.classes or site not in world.layout:
                continue
            u, call = world.layout[site]
            if isinstance(call, ir.IRCallStmt) and self.allow(u.qualname):
                self.support[q] += 1

    def rank(self, site, option):
        seq = self.chain.local_order(option.cls)
        return (
            -option.support,
            seq.index(site.owner),
            norm(option.cls),
            norm(option.member.scope.qualname),
        )

    def _choice(self, site, c):
        self.count["class_attempts"] += 1
        if not _trusted_class(self.world, self.ev, site, c):
            return
        method = _method(self.chain, site, c)
        if not method or method.binding not in ("method", "classmethod", "staticmethod"):
            return
        q = method.scope.qualname
        if not self.allow(q) or q in self.world.lens.ambiguous or len(self.world.keys[q]) != 1:
            return
        shape = _shape(site, method, self.count)
        if shape is None:
            return
        return Alternative(c, method, 0, self.support[c], shape)

    def options(self, site):
        classes = self.desc.get(site.owner, ())
        if len(classes) > _MAX_DESCENDANTS:
            self.count["over_descendant_cap"] += 1
            return ()
        per = defaultdict(list)
        for c in classes:
            item = self._choice(site, c)
            if item is None:
                self.count["rejected"] += 1
                continue
            self.count["class_accepted"] += 1
            per[item.member.scope.qualname].append(item)
        if len(per) > _MAX_MENU:
            self.count["over_menu_cap"] += 1
            return ()
        menu = []
        for values in per.values():
            best = min(values, key=lambda x: self.rank(site, x))
            menu.append(
                Alternative(best.cls, best.member, len(values) - 1, best.support, best.shape)
            )
        return tuple(sorted(menu, key=lambda x: self.rank(site, x)))

    def visit(self, requested=None):
        for u in self.world.units.values():
            if not self.allow(u.qualname):
                continue
            if requested is not None and norm(u.qualname) not in requested:
                continue
            host = _host(self.world, u)
            if not host:
                continue
            for st in u.stmts:
                if st.stmt_id in self.ev.closed:
                    continue
                item = _site(self.world, u, st, host)
                if not item:
                    continue
                self.count["sites"] += 1
                choices = self.options(item)
                if choices:
                    self.count["menus"] += 1
                    yield item, choices


# Terminal conditional publication. No alias, parameter or abstract object is
# installed. The model can select examples from a recomputed finite domain.
def _valid_symbol(q):
    return (
        type(q) is str
        and len(q) <= 300
        and q.isascii()
        and all(part.isidentifier() and len(part) <= 128 for part in q.split("."))
    )


def _valid_key(key):
    if type(key) is not tuple or len(key) != 2:
        return False
    host, pos = key
    if not _valid_symbol(host) or norm(host) != host:
        return False
    if type(pos) is not tuple or len(pos) != 4:
        return False
    if not all(type(x) is int and 0 <= x < 10**7 for x in pos):
        return False
    return pos[0] > 0 and pos[:2] < pos[2:]


def _requests(chosen, count):
    if type(chosen) is not dict or len(chosen) > 8192:
        count["bad_payload"] += 1
        return {}
    requests = {}
    for key, classes in chosen.items():
        if not _valid_key(key) or type(classes) is not tuple or len(classes) > _MAX_MENU:
            count["bad_payload"] += 1
            continue
        if not all(_valid_symbol(c) and c == norm(c) for c in classes):
            count["bad_payload"] += 1
            continue
        if len(set(classes)) != len(classes):
            count["duplicate"] += 1
            continue
        if classes:
            requests[key] = classes
        else:
            count["abstained"] += 1
    return requests


def _public(q):
    from pythonstan.frontend.semantic_index_v31 import production

    key = norm(q)
    if not _valid_symbol(key) or not production(key):
        return False
    denied = {
        "tests",
        "testing",
        "test",
        "fixtures",
        "fixture",
        "testdata",
        "conftest",
        "pytest",
        "examples",
        "site_packages",
        "vendor",
        "vendored",
        "third_party",
        "_vendor",
        "__pycache__",
    }
    return all(
        z.lower() not in denied and not z.lower().startswith(("test_", "fixture_"))
        for z in key.split(".")
    )


def _incoming(source, extra, needed, meter):
    sig = source.scope.param_sig
    users = len(sig.posonly_params) + len(sig.pos_or_kw_params) - 1
    if users < 0 or users + extra + len(needed) + len(sig.kwonly_params) > 96:
        return False
    keys = (*sig.kwonly_params, *sorted(needed))
    shape = ((None,) * (users + extra), tuple((k, None) for k in keys))
    meter["source_binder_attempts"] += 1
    return bind(source, None, None, shape) is not None


def _key(node):
    if isinstance(node, ast.Constant) and type(node.value) is str:
        return node.value


def _mutation_owner(stmt, parents, fn):
    """Accept only simple control flow for adding a literal keyword."""
    if parents.get(stmt) is fn:
        return "must"
    while isinstance(parents.get(stmt), ast.If):
        stmt = parents[stmt]
    return "may" if parents.get(stmt) is fn else None


def _subscript_effect(parent, outer, parents, fn):
    if isinstance(parent.ctx, ast.Load):
        return ("read", None)
    if not isinstance(parent.ctx, ast.Store) or not isinstance(outer, ast.Assign):
        return
    if len(outer.targets) != 1:
        return
    how = _mutation_owner(outer, parents, fn)
    key = _key(parent.slice)
    if how and key is not None:
        return how, key


def _mapping_effect(node, parents, fn):
    """Classify one occurrence of the private dict formed for **kwargs."""
    parent = parents[node]
    outer = parents.get(parent)
    if isinstance(parent, ast.Subscript) and parent.value is node:
        return _subscript_effect(parent, outer, parents, fn)
    if isinstance(parent, ast.keyword) and parent.arg is None and isinstance(outer, ast.Call):
        # Python duplicate-checks and copies an unpacking before the callee runs.
        return ("read", None)
    if not isinstance(parent, ast.Attribute) or not isinstance(outer, ast.Call):
        return
    if parent.value is not node or outer.func is not parent:
        return
    if parent.attr in ("get", "keys", "values", "items", "copy"):
        return ("read", None)
    if parent.attr != "setdefault" or outer.keywords or not 1 <= len(outer.args) <= 2:
        return
    if any(isinstance(n, ast.Starred) for n in outer.args):
        return
    statement = parents[outer]
    if not isinstance(statement, ast.Expr):
        return
    how = _mutation_owner(statement, parents, fn)
    key = _key(outer.args[0])
    if how and key is not None:
        return how, key


def _top(fn, expr, parents):
    node = expr
    while parents.get(node) is not fn:
        node = parents.get(node)
        if not isinstance(
            node,
            (
                ast.Call,
                ast.keyword,
                ast.Return,
                ast.Expr,
                ast.Assign,
                ast.Await,
                ast.If,
                ast.Try,
                ast.With,
                ast.While,
                ast.For,
                ast.ExceptHandler,
            ),
        ):
            return
    return node if node in fn.body else None


def _side_effects(fn, expr, stars, maps):
    parents = {n: parent for parent in ast.walk(fn) for n in ast.iter_child_nodes(parent)}
    head = _top(fn, expr, parents)
    if head is None:
        return
    must = set()
    may = set()
    for statement in fn.body[: fn.body.index(head) + 1]:
        for node in ast.walk(statement):
            if not isinstance(node, ast.Name) or node.id not in stars | maps:
                continue
            parent = parents[node]
            if node.id in stars:
                if not isinstance(parent, ast.Starred) or parents[parent] is not expr:
                    return
                continue
            effect = _mapping_effect(node, parents, fn)
            if effect is None:
                return
            mode, key = effect
            if mode == "read":
                continue
            if statement is head:
                return
            (must if mode == "must" else may).add(key)
    return must, must | may


def _bounds(st, option, source, interval, count):
    """Bind both endpoints for additive key sets. Check every intermediate set.

    Lower-bound success proves all required parameters are set. Upper-bound
    success excludes surprises, duplicate names and keyword/positional clashes.
    Each intermediate set then binds by the same Python argument rules.
    """
    lower, upper = interval
    argv, keys = option.shape
    extra = len(argv) - sum(not star for _, star in st.pos_args)
    missing = {k for k, name in keys if name is None}
    if not _incoming(source, extra, missing - lower, count):
        return False
    target = option.member
    bound = target.binding != "staticmethod"
    for added in (lower, upper) if lower != upper else (lower,):
        packed = argv, (*keys, *((k, None) for k in sorted(added - missing)))
        count["target_binder_attempts"] += 1
        if bind(target, st, None, packed, bound=bound) is None:
            return False
    if lower != upper:
        count["keyword_intervals"] += 1
    return True


def _packed(engine, site, option, count):
    """Validate an existential source/target signature pair, without passing values."""
    world = engine.world
    u, st = site.host, site.call
    source = world.member(site.owner, u.qualname.rpartition(".")[2])
    if not source or source.scope is not u or source.binding != "method":
        return False
    stars = {name for name, star in st.pos_args if star}
    maps = {name for k, name in st.kw_args if k is None}
    if any(world.binding.get((u.scope_id, name)) for name in stars | maps):
        return False
    fn = world.lens.defs[u.qualname].node
    calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _span(n) == _span(st)]
    if len(calls) != 1:
        return False
    interval = _side_effects(fn, calls[0], stars, maps)
    return interval is not None and _bounds(st, option, source, interval, count)


def _safe_target(world, site):
    """A source-level super() must not use a shadowed builtin or local class alias."""
    if site.label in ("__mro_entries__", "__prepare__"):
        return False
    if site.pivot is None:
        return True
    u = site.host
    if "super" in u.free_vars:
        return False
    tree = world.lens.modules.get(u.module_qualname)
    if tree is None:
        return False
    if any(
        isinstance(n, ast.ImportFrom) and any(x.name == "*" for x in n.names) for n in tree.body
    ):
        return False
    fn = world.lens.defs[u.qualname].node
    matched = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and _span(n) == _span(site.call)]
    if len(matched) != 1:
        return False
    proxy = matched[0].func.value
    if not proxy.args:
        return True
    name = proxy.args[0]
    if isinstance(name, ast.Attribute):
        name = name.value
    return isinstance(name, ast.Name) and name.id not in u.local_vars and name.id not in u.free_vars


def _emit(engine, site, option, idx, count):
    from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step

    st = site.call.stmt_id
    member = option.member
    if st in engine.ev.closed:
        count["closed_conflict"] += 1
        return
    if (st, member.scope.qualname) in engine.ev.exact or (
        st,
        member.scope.scope_id,
    ) in engine.table.events:
        count["covered"] += 1
        return
    if not _safe_target(engine.world, site):
        count["source_refused"] += 1
        return
    if site.packed and not _packed(engine, site, option, count):
        count["pack_refused"] += 1
        return
    form = "family_super" if site.pivot else "family_self"
    path = (Step(st, "selected_class", option.cls), Step(st, form, member.scope.qualname))
    proof = Origin(None, None, idx, path)
    engine.transfers.record(site.host, site.call, member, Receiver(option.cls, None), proof, form)
    count["emitted"] += 1
    if site.packed:
        count["forwarded"] += 1


def _apply(engine, domain, requests, count):
    asked = {host for host, _ in requests}
    offered = defaultdict(list)
    for item, alternatives in domain.visit(asked):
        if item.key in requests:
            offered[item.key].append((item, alternatives))
    offset = engine.table.count.get("directions", 0)
    for index, key in enumerate(sorted(requests)):
        if len(offered[key]) != 1:
            count["unaligned"] += 1
            continue
        site, menu = offered[key][0]
        lookup = {norm(c.cls): c for c in menu}
        selected = requests[key]
        if len(lookup) != len(menu) or not all(c in lookup for c in selected):
            count["off_domain"] += 1
            continue
        count["valid_sites"] += 1
        count["selected"] += len(selected)
        for cls in selected:
            _emit(engine, site, lookup[cls], offset + index, count)


def release(engine, chosen, *, allow=None):
    """After Search.run, take {(normalized_scope, source_span): (class_names, ...)}.

    The only new records have conditional provenance. A stale site, duplicate
    value or out-of-menu class refuses that row. No supplied target, source,
    proof, arity or evaluator data enters this interface.
    """
    from time import process_time_ns

    count = Counter()
    start = process_time_ns()
    requests = _requests(chosen, count)
    if requests and not engine.table.stop:
        permitted = _public if allow is None else lambda q: _public(q) and allow(q)
        domain = Domain(engine.world, engine.ev, allow=permitted)
        _apply(engine, domain, requests, count)
        count.update(domain.count)
    count["cpu_ns"] = process_time_ns() - start
    engine.table.count.update({"family_" + k: v for k, v in count.items()})
    return count
