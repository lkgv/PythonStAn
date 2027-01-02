"""Synthetic component paths on lowered Worlds without executing project source."""

from __future__ import annotations

import ast
import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import replace

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_routes_v31 as routes
from pythonstan.tcb_core.gates.indirection_v31.components_v31 import (
    CHANNEL,
    DISCOVERY,
    Limits,
    Scanner,
    Step,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_world_v31 import World


def make_world(source, module="demokit", *, tainted=(), prefix=False):
    builder = IRAndCFGBuilder(typed_context_protocol=True)
    units = {}
    trees = []
    hashes = {}
    for name, text in ([("unrelated", "def inert():\n    return 1\n")] if prefix else []) + [
        (module, source)
    ]:
        path = "<" + name + ">"
        tree = ast.parse(text, path)
        tac = TACLoweringPass(path).lower_module(tree)
        scopes, _ = builder.build_module(path, name, text, tac)
        units.update((u.scope_id, u) for u in scopes)
        hashes[name] = hashlib.sha256(text.encode()).hexdigest()
        trees.append((name, tree, False))
    lens = Lens.from_trees(trees, hashes)
    return World(lens, units, frozenset(tainted))


SOURCE = """from pkgutil import resolve_name as load

class Task:
    tag = "task"
    needs = ()
    def __init__(self, owner, **options):
        pass
    def mount(self, owner):
        if owner.enabled:
            owner.active.append(self)
    def begin(self, owner):
        pass
    def pause(self, owner):
        pass
    def notify(self, owner, event):
        pass

class Decoy:
    def __init__(self, context, **unused):
        pass
    def begin(self, owner):
        pass

class Ordering:
    def __init__(self, pairs):
        self.edges = {}
        self.update(pairs)
    def update(self, pairs):
        for key, linked in list(pairs):
            self.add(key)
    def add(self, key):
        self.edges.setdefault(key, [])
    def __iter__(self):
        return iter(self.edges)
    def sorted_keys(self):
        out = []
        for key in self:
            out.append(key)
        return out

class Plan:
    def __init__(self):
        self.pool = set(self.defaults)
    def outputs(self):
        return dict((self.item(name) for name in self.pool))
    def item(self, name):
        cls = load(name)
        return cls.tag, cls
    def order(self, mapping):
        pairs = ((obj, obj.needs) for obj in mapping.values())
        graph = Ordering(pairs)
        return graph.sorted_keys()
    def install(self, owner, **options):
        running = self.running = []
        entries = self.outputs()
        for cls in self.order(entries):
            item = cls(owner, **options)
            running.append(item)
        for item in running:
            item.mount(owner)
    def activate(self, owner):
        for i, item in enumerate((obj for obj in owner.active if obj is not None)):
            item.begin(owner)
    def send(self, owner, key, args=()):
        for task in reversed(owner.active):
            method = getattr(task, key, None)
            if method is not None:
                method(owner, *args)
    def stop(self, owner):
        self.send(owner, 'pause')

class Host:
    class Setup(Plan):
        defaults = ['demokit:Task']
    def prepare(self, **options):
        self.active = []
        self.plan = self.Setup()
        self.plan.install(self, **options)
    def begin(self):
        self.plan.activate(self)
    def halt(self):
        self.plan.stop(self)
    def ping(self, event):
        self.plan.send(self, 'notify', args=(event,))
"""


def audit(w, rows):
    data = []
    seen = set()
    names = Counter()
    for row in rows:
        assert routes.reason(w, row) is None, (row.caller, row.target, routes.reason(w, row))
        assert routes.signed_target(row)
        assert row.path[-1] == Step("bind", row.statement, row.target)
        assert row.level == "structural" and row.gaps and len(row.path) <= 64
        assert not {"unknown-unpack", "empty-unpack"} & set(row.gaps)
        ops = [s.operation for s in row.path]
        assert "collection" in ops and "class" in ops and "construct" in ops
        assert len(ops) == len(set(row.path))
        assert all(s.site in w.layout for s in row.path)
        assert isinstance(w.layout[row.statement][1], ir.IRCallStmt)
        if row.family == "collection_getattr":
            assert "getattr" in ops
        if "keyword-witness" in ops:
            assert "existential-arguments" in row.gaps and "open-keywords" in row.gaps
        addr, parts = routes.identify(w, CHANNEL, row)
        assert addr not in seen
        seen.add(addr)
        q = addr.query()
        assert q.subject == ".".join(map(str, row.span))
        assert q.members == ("path=" + CHANNEL, "target=" + addr.target, "trace=" + addr.proof)
        if CHANNEL in routes.FAMILIES:
            assert routes.Direction.request(q) == addr
        data.append((addr.host, addr.span, addr.target, addr.channel, addr.proof))
        names.update(ops)
    return data, dict(sorted(names.items()))


def match(w, directions, limits=DISCOVERY):
    # Recompute trusted paths, never trust the submitted symbol or a hash alone.
    selected = set(directions)
    hits = defaultdict(list)
    addr = {(q.host, q.span) for q in selected}
    focus = {
        sid
        for sid, (u, st) in w.layout.items()
        if isinstance(st, ir.IRCallStmt) and (routes.norm(u.qualname), _span(st)) in addr
    }
    for row in Scanner(w, limits).scan(focus):
        if routes.reason(w, row) or not routes.signed_target(row):
            continue
        d, _ = routes.identify(w, CHANNEL, row)
        if d in selected:
            hits[d].append(row)
    return {d: vals[0] for d, vals in hits.items() if len(vals) == 1}


passed = []
counts = Counter()
INIT = "__init__"
BASE = {INIT, "mount", "begin", "pause", "notify"}
DOM = {INIT, "mount"}


def hit(k, good):
    if not good:
        raise AssertionError(k)
    passed.append(k)


def edit(*changes, src=SOURCE):
    for old, new in changes:
        assert src.count(old) == 1, (src.count(old), old)
        src = src.replace(old, new)
    return src


def check(label, expected, *changes, src=SOURCE, limits=Limits(), tainted=(), requires=()):
    code = edit(*changes, src=src)
    w = make_world(code, tainted=tainted)
    s = Scanner(w, limits)
    rows = s.scan()
    data, _ = audit(w, rows)
    observed = {r.target.split(".")[-1] for r in rows}
    if observed != set(expected):
        print(
            "FAIL",
            label,
            "expected",
            sorted(expected),
            "observed",
            sorted(observed),
            dict(s.count),
            flush=True,
        )
        raise AssertionError(label)
    assert all(r.target.startswith("demokit.Task.") for r in rows), rows
    for k in requires:
        assert s.count[k] > 0, (label, k, s.count)
    assert s.count["native_success"] + s.count["failed_binds"] == s.count["native_binds"]
    for row in rows:
        expanded = s.full[row]
        assert expanded[-1] == row.path[-1]
        for step in expanded:
            if step.operation == "bind":
                assert step in row.path
            assert step.site in w.layout
        if len(expanded) > limits.path:
            _, steps = routes.identify(w, CHANNEL, row._replace(path=expanded))
            sha = hashlib.sha256(json.dumps(steps, separators=(",", ":")).encode()).hexdigest()
            assert any(z.operation == "full-path" and z.symbol == sha for z in row.path)
    passed.append(label)
    counts.update(s.count)
    return w, s, rows, data


def positive():
    w, s, rows, data = check("five endpoints", BASE)
    hit(
        "concrete tuple with dynamic name",
        all(
            "tuple-expansion" in {z.operation for z in r.path}
            for r in rows
            if r.family == "collection_getattr"
        ),
    )
    hit("symbolic keyword witness on every endpoint", all("open-keywords" in r.gaps for r in rows))
    hit("no exact output", all(r.level == "structural" and r.gaps for r in rows))
    hit("shared shape", set(s.witnesses.values()) == {("_open_argument",)})
    raw = {z.operation for z in s.full[next(r for r in rows if r.target.endswith(".notify"))]}
    hit(
        "complete origin and bridges",
        {
            "class",
            "collection",
            "iterate",
            "construct",
            "bind",
            "append",
            "resolve-symbol",
            "key-install",
            "getattr",
            "tuple-expansion",
            "mapping-expansion",
        }
        <= raw,
    )
    w2 = make_world(SOURCE, prefix=True)
    sc = Scanner(w2)
    rows2 = sc.scan()
    hit(
        "changed statement numbers",
        all(x.statement != y.statement for x, y in zip(rows, rows2, strict=True)),
    )
    hit("normalized identity stable", audit(w2, rows2)[0] == data)
    hit("deterministic repeat", Scanner(w).scan() == rows)
    hit("no focus", Scanner(w).scan(set()) == ())
    for site in sorted({r.statement for r in rows}):
        hit(
            "focused exact subset " + str(site),
            Scanner(w).scan({site}) == tuple(r for r in rows if r.statement == site),
        )
    ds = [routes.identify(w, CHANNEL, x)[0] for x in rows]
    hit("rechecked addresses", set(match(w2, ds)) == set(ds))
    for key, new in (
        ("proof", "0" * 64),
        ("host", "demokit.Host.ping"),
        ("target", "demokit.Decoy.begin"),
        ("span", (1, 1, 1, 2)),
        ("channel", "wrong"),
    ):
        hit("reject tampered " + key, not match(w, [replace(ds[0], **{key: new})]))
    mutated = make_world(edit(("self.active = []", "self.inactive = []")))
    hit("stale owner field", not match(mutated, [next(d for d in ds if d.target.endswith(".begin"))]))
    try:
        s.scan()
    except RuntimeError:
        passed.append("single-use scanner")
    else:
        raise AssertionError("reused scanner")


def packs():
    source = edit(
        ("def prepare(self, **options):", "def prepare(self):"),
        ("self.plan.install(self, **options)", "self.plan.install(self)"),
    )
    _, s, rows, _ = check("known empty forwarding", BASE, src=source)
    hit("empty concrete remains concrete", all("existential-arguments" not in row.gaps for row in rows))
    source = edit(
        ("def prepare(self, **options):", "def prepare(self):"),
        ("self.plan.install(self, **options)", "self.plan.install(self, permit=1)"),
        ("def __init__(self, owner, **options):", "def __init__(self, owner, *, permit):"),
    )
    _, s, rows, _ = check("explicit common keyword", BASE, src=source)
    hit("concrete keyword remains concrete", all("open-keywords" not in row.gaps for row in rows))
    ctor = "def __init__(self, owner, **options):"
    _, s, rows, _ = check(
        "required common completion",
        BASE,
        (ctor, "def __init__(self, owner, *, permit):"),
        requires=("failed_binds",),
    )
    hit("mandatory witness carried through", set(s.witnesses.values()) == {("permit",)})
    _, s, rows, _ = check("existential zero residual", BASE, (ctor, "def __init__(self, owner):"))
    hit(
        "zero residual remains conditional",
        set(s.witnesses.values()) == {()} and all("existential-arguments" in r.gaps for r in rows),
    )
    check(
        "outer consumed key",
        (),
        (ctor, "def __init__(self, owner, *, permit):"),
        ("def prepare(self, **options):", "def prepare(self, *, permit, **options):"),
        requires=("excluded_key",),
    )
    check(
        "intermediary consumed key",
        (),
        (ctor, "def __init__(self, owner, *, permit):"),
        ("def install(self, owner, **options):", "def install(self, owner, *, permit, **options):"),
        requires=("failed_binds",),
    )
    check(
        "mandatory positional-only",
        (),
        (ctor, "def __init__(self, owner, extra, /, **options):"),
        requires=("failed_binds",),
    )
    check("incompatible constructor", (), (ctor, "def __init__(self):"), requires=("failed_binds",))
    check(
        "helper missing positional",
        (),
        ("def update(self, pairs):", "def update(self, pairs, required):"),
        requires=("failed_binds",),
    )
    check(
        "duplicate explicit key",
        (),
        ("self.plan.install(self, **options)", "self.plan.install(self, owner=7, **options)"),
        requires=("failed_binds",),
    )
    check(
        "duplicate expanded key",
        (),
        (
            "self.plan.install(self, **options)",
            "self.plan.install(self, fixed=7, **{'fixed': 5}, **options)",
        ),
        requires=("failed_binds",),
    )
    check(
        "invalid key type",
        (),
        ("self.plan.install(self, **options)", "self.plan.install(self, **{1: 7})"),
    )
    check(
        "arbitrary expansion",
        (),
        ("self.plan.install(self, **options)", "self.plan.install(self, **mystery())"),
        requires=("unresolved_arity",),
    )
    check(
        "mutated pack",
        (),
        ("entries = self.outputs()", "options.clear()\n        entries = self.outputs()"),
        requires=("pack_mutation",),
    )
    check(
        "unknown star stays open",
        BASE - {"pause", "notify"},
        ("method(owner, *args)", "method(owner, *foreign())"),
        requires=("unresolved_arity",),
    )
    check(
        "wrong method shape",
        BASE - {"notify"},
        ("def notify(self, owner, event):", "def notify(self, owner, event, other):"),
        requires=("failed_binds",),
    )
    check(
        "unknown dynamic name",
        BASE - {"pause", "notify"},
        ("getattr(task, key, None)", "getattr(task, opaque(), None)"),
    )


def carriers():
    check(
        "direct classes",
        BASE,
        ("defaults = ['demokit:Task']", "defaults = [Task]"),
        ("cls = load(name)", "cls = name"),
    )
    check("unknown class string", (), ("defaults = ['demokit:Task']", "defaults = ['foreign:Task']"))
    check(
        "unrecognized import",
        (),
        ("from pkgutil import resolve_name as load", "from outside import choose as load"),
    )
    check("resolver shadow", (), ("cls = load(name)", "load = other\n        cls = load(name)"))
    check("nonmatching mapping", (), ("return cls.tag, cls", "return cls, cls.tag"))
    check("wrong graph coordinate", (), ("self.add(key)", "self.add(linked)"))
    check("graph drops members", (), ("return out", "return []"))
    check(
        "unrelated constructor", (), ("item = cls(owner, **options)", "item = Decoy(owner, **options)")
    )
    check(
        "replaced collection",
        (),
        ("self.pool = set(self.defaults)", "self.pool = set(self.defaults)\n        self.pool = []"),
    )
    check(
        "cleared holder",
        DOM,
        (
            "self.plan.install(self, **options)",
            "self.plan.install(self, **options)\n        self.active.clear()",
        ),
    )
    check(
        "wrong parent",
        DOM,
        ("self.plan.install(self, **options)", "self.plan.install(self.other, **options)"),
    )
    check("wrong field", DOM, ("owner.active.append(self)", "owner.inactive.append(self)"))
    check("dead registration", DOM, ("if owner.enabled:", "if False:"))
    check("replaced component", set([INIT]), ("running.append(item)", "running.append(Decoy())"))
    check(
        "wrong enumerated value",
        BASE - {"begin"},
        ("for i, item in enumerate", "for item, i in enumerate"),
    )
    check("filtered item", BASE - {"begin"}, ("if obj is not None", "if False"))
    check(
        "shadowed getattr",
        BASE - {"pause", "notify"},
        (
            "method = getattr(task, key, None)",
            "getattr = other\n            method = getattr(task, key, None)",
        ),
    )
    check(
        "unrelated literal",
        BASE - {"pause"},
        ("self.send(owner, 'pause')", "self.send(owner, 'absent')"),
    )
    check(
        "custom new",
        (),
        ('    tag = "task"', '    def __new__(cls):\n        return None\n    tag = "task"'),
        requires=("custom_new",),
    )
    check(
        "nonunique installation",
        (),
        ("self.plan = self.Setup()", "self.plan = self.Setup()\n        self.plan = Decoy()"),
        requires=("replaced_carrier",),
    )
    check("class declaration shadow", (), ("class Host:", "Task = Decoy\nclass Host:"))
    check("tainted module", (), tainted=("demokit",))
    for key in ("depth", "contexts", "operations", "path"):
        reason = {
            "depth": "depth_limit",
            "contexts": "context_limit",
            "operations": "operation_limit",
            "path": "path_limit",
        }[key]
        check(key + " limit", (), limits=Limits(**{key: 1}), requires=(reason,))
    for n in (0, -1, 65):
        try:
            Limits(path=n)
        except ValueError:
            passed.append("reject invalid limit " + str(n))
        else:
            raise AssertionError("bad limit")


def additional():
    _, s, rows, _ = check(
        "with body", BASE, ("self.plan.stop(self)", "with scope():\n            self.plan.stop(self)")
    )
    hit(
        "with requires conditional entry",
        any("context-entered" in r.gaps and r.target.endswith("pause") for r in rows),
    )
    check(
        "forwarded keyword update",
        (),
        ("entries = self.outputs()", "options.update(phase=5)\n        entries = self.outputs()"),
        requires=("pack_mutation",),
    )
    check(
        "indirect pack mutation",
        (),
        (
            "entries = self.outputs()",
            "alias = options\n        alias.pop('reserved',None)\n        entries = self.outputs()",
        ),
        requires=("pack_mutation",),
    )
    check(
        "unavailable alias receiver", DOM, ("owner.active.append(self)", "unrelated.active.append(self)")
    )
    check(
        "notify requires actual extra",
        BASE - {"notify"},
        ("args=(event,)", "args=()"),
        requires=("failed_binds",),
    )
    check(
        "reassigned method",
        BASE - {"notify"},
        ("    def mount(self, owner):", "        self.notify = False\n    def mount(self, owner):"),
        requires=("member_reassigned",),
    )
    check(
        "setattr shadow",
        BASE - {"notify"},
        (
            "    def mount(self, owner):",
            "        setattr(self, 'notify', lambda *x: None)\n    def mount(self, owner):",
        ),
        requires=("member_reassigned",),
    )
    check(
        "no dispatch after dead call",
        BASE - {"notify"},
        (
            "self.plan.send(self, 'notify', args=(event,))",
            "return\n        self.plan.send(self, 'notify', args=(event,))",
        ),
    )
    check(
        "reader mutation independent",
        BASE - {"begin"},
        ("self.plan.activate(self)", "self.active.clear()\n        self.plan.activate(self)"),
    )
    check(
        "same field wrong owner",
        DOM,
        ("owner.active.append(self)", "self.active = []\n            self.active.append(self)"),
    )
    check("no loader bypass", (), ("cls = load(name)", "cls = name"))
    check(
        "invalid registration shape",
        set([INIT]),
        ("def mount(self, owner):", "def mount(self, owner, mandatory):"),
        requires=("failed_binds",),
    )
    check(
        "unrecognized callback signature",
        BASE - {"pause"},
        ("def pause(self, owner):", "def pause(self, *, owner):"),
        requires=("failed_binds",),
    )
    check(
        "static method descriptor",
        BASE - {"notify"},
        (
            "    def notify(self, owner, event):",
            "    @staticmethod\n    def notify(self, owner, event):",
        ),
    )
    check(
        "class shadow duplicate signal",
        (),
        ('    tag = "task"', '    tag = "task"'),
        ("class Decoy:", "class Task:\n    pass\nclass Decoy:"),
    )
    check(
        "getter is not a method",
        BASE - {"pause"},
        ("    def pause(self, owner):", "    @property\n    def pause(self, owner):"),
    )


def delegation():
    direct = edit(
        (
            "def begin(self, owner):\n        pass\n    def pause",
            "def begin(self, owner):\n        return self.select(owner)\n    def select(self, owner):\n        if owner.enabled:\n            return self.configure(owner)\n    def configure(self, owner):\n        pass\n    def pause",
        )
    )
    _, _, _, basic = check("no delegate discovery by default", BASE, src=direct)
    _, _, _, one = check("one delegate", BASE | {"select"}, src=direct, limits=Limits(delegates=1))
    _, s, rows, two = check(
        "two delegates", BASE | {"select", "configure"}, src=direct, limits=Limits(delegates=2)
    )
    hit("monotone delegation", set(basic) < set(one) < set(two))
    hit(
        "delegate remains conditional",
        all(
            "delegate-condition" in r.gaps and any(z.operation == "same-receiver" for z in r.path)
            for r in rows
            if r.family == "collection_delegate"
        ),
    )
    check(
        "delegate cannot switch receivers",
        BASE,
        ("return self.select(owner)", "return owner.select(owner)"),
        src=direct,
        limits=Limits(delegates=2),
    )
    check(
        "delegate ignores dead branch",
        BASE,
        ("return self.select(owner)", "if False:\n            return self.select(owner)"),
        src=direct,
        limits=Limits(delegates=2),
    )
    check(
        "delegate binder rejection",
        BASE,
        ("return self.select(owner)", "return self.select()"),
        src=direct,
        limits=Limits(delegates=2),
        requires=("rejected_arity",),
    )
    check(
        "unproved aggregate delegate",
        BASE,
        ("return self.select(owner)", "return self.select(*incoming())"),
        src=direct,
        limits=Limits(delegates=2),
        requires=("unresolved_arity",),
    )
    check(
        "changed first formal",
        BASE,
        ("return self.select(owner)", "self = other\n        return self.select(owner)"),
        src=direct,
        limits=Limits(delegates=2),
    )
    for n in (-1, 3):
        try:
            Limits(delegates=n)
        except ValueError:
            passed.append("reject invalid delegate bound " + str(n))
        else:
            raise AssertionError("delegate bound")


def standalone():
    src = """class Task:
    def __init__(self, owner):
        pass
    def begin(self, owner):
        pass
class Process:
    available = (Task,)
    def prepare(self):
        self.running = []
        for entry in reversed(self.available):
            self.running.append(entry(self))
    def go(self):
        for task in self.running:
            task.begin(self)
"""
    _, s, rows, _ = check("same-owner collection", {INIT, "begin"}, src=src)
    hit("open external owner", all("external-owner" in row.gaps for row in rows))
    check(
        "same-owner reassignment",
        (),
        ("self.running = []", "self.available = []\n        self.running = []"),
        src=src,
    )
    check(
        "same-owner different list",
        {INIT},
        ("for task in self.running:", "for task in self.other:"),
        src=src,
    )
    check(
        "same-owner missing required",
        (),
        ("entry(self)", "entry()"),
        src=src,
        requires=("failed_binds",),
    )


def test_component_paths():
    passed.clear()
    counts.clear()
    positive()
    packs()
    carriers()
    additional()
    delegation()
    standalone()
    assert len(passed) == 106
    assert counts["failed_binds"] > 0
    assert counts["native_binds"] == counts["native_success"] + counts["failed_binds"]
