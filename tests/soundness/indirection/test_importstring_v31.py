"""Symbolic import routes stay conditional and retain a terminal native receipt."""

from __future__ import annotations

import ast
import hashlib
from collections import Counter
from dataclasses import replace

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_routes_v31 as routes
from pythonstan.tcb_core.gates.indirection_v31.importstring_v31 import (
    CHANNEL,
    DISCOVERY,
    Limits,
    Scanner,
    Step,
    checksum,
    identity,
    tier,
)
from pythonstan.tcb_core.gates.witness_world_v31 import World


def make_world(source, module="demokit", *, tainted=(), prefix=False):
    builder = IRAndCFGBuilder(typed_context_protocol=True)
    units = {}
    trees = []
    hashes = {}
    modules = {"unrelated": "def inert():\n    return 1\n"} if prefix else {}
    modules.update({module: source} if type(source) is str else source)
    for name, text in modules.items():
        path = "<" + name + ">"
        tree = ast.parse(text, path)
        tac = TACLoweringPass(path).lower_module(tree)
        scopes, _ = builder.build_module(path, name, text, tac)
        units.update((u.scope_id, u) for u in scopes)
        hashes[name] = hashlib.sha256(text.encode()).hexdigest()
        trees.append((name, tree, any(x.startswith(name + ".") for x in modules)))
    lens = Lens.from_trees(trees, hashes)
    return World(lens, units, frozenset(tainted))


DIRECT = """from pkgutil import resolve_name as lookup
def hit(a, *, mode):
    return a
def drive():
    return lookup('demokit:hit')(1, mode=2)
"""

FORWARD = """from kombu.utils.imports import symbol_by_name as load
def relay(symbol, *p, **k):
    return load(symbol)(*p, **k)
class Widget:
    def __init__(self, payload, /, *, fmt):
        self.payload = payload
class Factory:
    spec = 'demokit:Widget'
    def __init__(self, choice=None):
        self.spec = choice or self.spec
    def get(self):
        return relay(self.spec, 5, fmt='xml')
"""

REGISTRY = """from kombu.utils.imports import symbol_by_name
def left(*, n):
    return n
def right(*, n):
    return n
ROUTES = {'l':'demokit:left', 'r':'demokit.right'}
def choose(key):
    fn = symbol_by_name(key, ROUTES)
    return fn
def pair(tag):
    return choose(tag), 2
def use():
    func, size = pair('r')
    return func(n=size)
"""

ENTRY = """import pkg_resources
def hit(x):
    return x
def lookup(symbol):
    ep = pkg_resources.EntryPoint.parse('invoke=' + symbol)
    return ep.resolve()
def drive():
    func = lookup('demokit:hit')
    return func(3)
"""

IMPORTER = """from kombu.utils.imports import symbol_by_name
from importlib import import_module as import_impl
def hit(x):
    return x
def custom(name, finder=None):
    if finder is None:
        finder = import_impl
    return finder(name)
def drive():
    fn = symbol_by_name('demokit:hit', imp=custom)
    return fn(3)
"""

BOUNDARY = """from pkgutil import resolve_name
def hit(a, /, *, filter):
    return a
def bridge(name, *args, **kwargs):
    return resolve_name(name)(*args, **kwargs)
def outside(*more, **opts):
    return bridge('demokit.hit', *more, **opts)
"""

LOCAL = """from pkgutil import resolve_name
def hit(x):
    return x
class Hook:
    def __init__(self, cb):
        self.cb = cb
def drive():
    obj = Hook(resolve_name('demokit:hit'))
    return obj.cb(3)
"""

COLLECTION = """from pkgutil import resolve_name
def hit(x):
    return x
AVAILABLE = {'demokit.hit'}
class Run:
    defaults = AVAILABLE
    def __init__(self, opts=None):
        self.functions = set(self.defaults) if opts is None else opts
        self.results = [resolve_name(word)(self) for word in self.functions]
"""

REMOTE = """import functools
import pkg_resources
def hit(a, b):
    return a
def lookup(spec):
    ep = pkg_resources.EntryPoint.parse('run=' + spec)
    return ep.resolve()
class Reader:
    def __init__(self):
        self.active = True
    def get(self, raw, *, context):
        return raw % context
class Setup:
    def activate(self):
        parser = Reader()
        return self.build(parser)
    def build(self, parser):
        def select(default, **kwargs):
            kwargs['context'] = {}
            return parser.get(default, **kwargs)
        spec = select('demokit:hit')
        fn = lookup(spec)
        units = make_list(Item)
        return Registry(fn, units)
def make_list(kind=None):
    if kind is None:
        kind = Fallback
    items = []
    for index in range(3):
        z = kind()
        items.append(z)
    items.reverse()
    return items
class Registry:
    def __init__(self, handle, items):
        self.handle = handle
        self.items = items
    def launch(self):
        return Factory(self)
@functools.total_ordering
class Parent:
    def __init__(self, registry):
        self.registry = registry
        self.jobs = []
        for item in self.registry.items:
            self.jobs.append(item.produce(self))
    def __eq__(self, other):
        return self is other
    def __lt__(self, other):
        return False
class Factory(Parent):
    def __init__(self, registry):
        Parent.__init__(self, registry)
class Item:
    def __init__(self):
        self.live = True
    def produce(self, group):
        job = Job(self)
        job.group = group
        return job
    def hook(self, job):
        return Dispatch(job)
class Job:
    def __init__(self, item):
        self.item = item
    def run(self):
        return self.item.hook(self)
class Dispatch:
    def __init__(self, job):
        self.job = job
    def route(self, a, b):
        return self.job.group.registry.handle(a, b)
"""

WIRE = (
    DIRECT
    + FORWARD
    + REGISTRY
    + """
def extra(v):
    return v
def other():
    return lookup('demokit:extra')(4)
"""
)


def verify(w, s, rows):
    out = []
    hist = Counter()
    assert s.stats["native_binds"] == s.stats["native_success"] + s.stats["failed_binds"]
    assert s.stats["enumerated"] == s.stats["existential"] + s.stats["fully_shaped"]
    assert s.stats["enumerated"] >= len(rows)
    for r in rows:
        assert routes.reason(w, r) is None and routes.signed_target(r)
        assert r.level == "structural" and "positive-path" in r.gaps
        assert isinstance(w.layout[r.statement][1], ir.IRCallStmt)
        assert r.path[-1] == Step("bind", r.statement, r.target)
        assert len(r.path) <= 64 and len(r.path) == len(set(r.path))
        full = s.full[r]
        assert full[-1] == r.path[-1]
        assert all(st.site in w.layout for st in full)
        assert all(
            st in r.path
            for st in full
            if st.operation
            in (
                "bind",
                "entry-shape",
                "helper-bind",
                "importer-shape",
                "receiver-bind",
                "carrier-constructor",
                "constructor-bind",
                "carrier-bind",
            )
        )
        assert len(full) == len(set(full))
        assert s.origins[identity(r)]
        assert s.support[r]
        if full != r.path:
            assert [z.symbol for z in r.path if z.operation == "full-path"] == [checksum(w, full)]
        ops = {st.operation for st in full}
        assert {"literal", "bind", "resolved-definition", "loader"} <= ops
        assert ops & {"resolve-string", "module-member"}
        assert not {"empty-unpack", "unknown-unpack"} & set(r.gaps)
        assert ("existential-arguments" in r.gaps) == bool(
            {"positional-witness", "keywords-witness"} & ops
        )
        if tier(r) == 2:
            assert {"selected-store", "selected-read", "carrier-read", "carrier-write"} <= ops
        if tier(r) == 3:
            assert "external-selector" in r.gaps and "select-key" in ops
        d, parts = routes.identify(w, CHANNEL, r)
        if full == r.path:
            assert d.channel == CHANNEL
        q = d.query()
        assert q.subject == ".".join(map(str, r.span))
        assert q.members == ("path=" + CHANNEL, "target=" + d.target, "trace=" + d.proof)
        if CHANNEL in routes.FAMILIES:
            assert routes.Direction.request(q) == d
        hist.update(st.operation for st in full)
        out.append(d)
    assert len(set(out)) == len(out)
    return out, dict(sorted(hist.items()))


def match(w, addresses, limits=DISCOVERY):
    focus = routes._focus(w, addresses)
    s = Scanner(w, limits)
    rows = s.scan(focus)
    found = verify(w, s, rows)[0]
    return {d: r for r, d in zip(rows, found, strict=True) if d in addresses}


passed = []

failed = []

totals = Counter()


def check_case(name, ok):
    if ok:
        passed.append(name)
    else:
        print("FAIL", name)
        failed.append(name)


def edit(text, *pairs):
    for before, after in pairs:
        if text.count(before) != 1:
            raise ValueError(before)
        text = text.replace(before, after)
    return text


def check(name, src, want, *pairs, limits=DISCOVERY, tainted=(), counts=()):
    text = edit(src, *pairs) if pairs else src
    w = make_world(text, tainted=tainted)
    s = Scanner(w, limits)
    rows = s.scan()
    d, hist = verify(w, s, rows)
    have = {r.target.removeprefix("demokit.") for r in rows}
    good = have == set(want) and all(s.stats[k] for k in counts)
    if not good:
        print(name, "wanted", want, "have", sorted(have), "counts", dict(s.stats))
    check_case(name, good)
    totals.update(s.stats)
    return w, s, rows, d


def positives():
    check("direct alias", DIRECT, {"hit"}, limits=Limits())
    check("class default", FORWARD, {"Widget.__init__"})
    check("registry", REGISTRY, {"right"}, limits=Limits())
    check("entrypoint", ENTRY, {"hit"})
    check("custom import", IMPORTER, {"hit"})
    check("common packet", BOUNDARY, {"hit"}, counts=("packet_trials", "existential"))
    check("captured field", LOCAL, {"hit"})
    check("iteration", COLLECTION, {"hit"})
    check("remote object", REMOTE, {"hit"}, counts=("shortened", "carrier_links"))
    check("synthetic wire", WIRE, {"hit", "Widget.__init__", "right", "extra"})


def resolution():
    target = {"hit"}
    check("dotted path", DIRECT, target, ("demokit:hit", "demokit.hit"))
    check(
        "locate",
        DIRECT,
        target,
        ("pkgutil import resolve_name", "pydoc import locate"),
        ("demokit:hit", "demokit.hit"),
    )
    check(
        "locate rejects colon", DIRECT, (), ("pkgutil import resolve_name", "pydoc import locate")
    )
    check(
        "external dotted",
        DIRECT,
        target,
        ("pkgutil import resolve_name", "django.utils.module_loading import import_string"),
        ("demokit:hit", "demokit.hit"),
    )
    check(
        "external colon refused",
        DIRECT,
        (),
        ("pkgutil import resolve_name", "django.utils.module_loading import import_string"),
    )
    check("unauthenticated external", DIRECT, (), ("pkgutil import", "forged import"))
    check("unbound lookalike", DIRECT, (), ("from pkgutil import resolve_name as lookup", ""))
    check("local shadow", DIRECT, (), ("def drive():", "def drive(lookup):"))
    check("global replacement", DIRECT, (), ("def drive():", "lookup = foreign\ndef drive():"))
    check(
        "import after use",
        DIRECT,
        (),
        ("def drive():", "def drive():"),
        (
            "    return lookup('demokit:hit')(1, mode=2)",
            "    return lookup('demokit:hit')(1, mode=2)\n    from pkgutil import resolve_name as lookup",
        ),
    )
    check("wildcard namespace", DIRECT, (), ("def drive():", "from addon import *\ndef drive():"))
    check("tainted module", DIRECT, (), tainted=("demokit",))
    check(
        "duplicate declaration",
        DIRECT,
        (),
        ("def drive():", "def hit(a, *, mode):\n    return 0\ndef drive():"),
    )
    check("stale symbol declaration", DIRECT, (), ("def drive():", "hit = unknown\ndef drive():"))
    check("decorated function", DIRECT, (), ("def hit", "@decorate\ndef hit"))
    check(
        "extra resolver argument",
        DIRECT,
        (),
        ("lookup('demokit:hit')", "lookup('demokit:hit', False)"),
        counts=("loader_protocol",),
    )
    check(
        "resolver unpack",
        DIRECT,
        (),
        ("lookup('demokit:hit')", "lookup(*('demokit:hit',))"),
        counts=("loader_spread",),
    )
    check(
        "unrelated literal",
        DIRECT,
        (),
        ("lookup('demokit:hit')", "lookup(user_setting)"),
        ("def drive():", "S = 'demokit:hit'\ndef drive(user_setting):"),
    )
    check("never invoked", DIRECT, (), ("(1, mode=2)", ""))
    check(
        "stale return",
        DIRECT,
        (),
        (
            "return lookup('demokit:hit')(1, mode=2)",
            "cb = lookup('demokit:hit')\n    cb = foreign\n    return cb(1, mode=2)",
        ),
        counts=("overwritten",),
    )
    for text in (
        "demokit::hit",
        "demokit:hit()",
        "demokit:miss",
        "extern.hit",
        "demokit.foo.hit",
        "demokit:hit.more",
        "hit",
        "demokit:__init__",
        " demokit.hit",
    ):
        check("malformed or absent " + text, DIRECT, (), ("demokit:hit", text))
    package = {
        "suite.maker": "from pkgutil import resolve_name as resolve\n",
        "suite.live": "from suite.maker import resolve as r\ndef invoke():\n    return r('suite.target:hit')(3)\n",
        "suite.target": "def hit(n):\n    return n\n",
    }
    check("signed reexport", package, {"suite.target.hit"})
    check("tainted bridge", package, (), tainted=("suite.maker",))
    check("tainted origin", package, (), tainted=("suite.target",))
    check("tainted host", package, (), tainted=("suite.live",))
    check(
        "import name captured locally",
        {**package, "pkgutil": "def resolve_name(name):\n    return obj\n"},
        (),
    )
    check("normalized collision", {**package, "src.suite.target": package["suite.target"]}, ())
    module = """import importlib as lib
def hit(a):
    return a
def drive():
    m = lib.import_module('demokit')
    return m.hit(1)
"""
    check("importlib module attribute", module, target)
    check("getattr after import", module, target, ("m.hit", "getattr(m, 'hit')"))
    check("wrong attribute", module, (), ("m.hit", "m.miss"))
    check(
        "shadowed getattr",
        module,
        (),
        ("m.hit", "getattr(m, 'hit')"),
        ("def drive():", "def drive(getattr):"),
    )
    check(
        "unsupported dynamic getattr",
        module,
        (),
        ("m.hit", "getattr(m, tag)"),
        ("def drive():", "def drive(tag):"),
    )
    check("unrelated module", module, (), ("'demokit'", "'elsewhere'"))
    check("module constructor arity", module, (), ("m.hit(1)", "m.hit()"), counts=("failed_binds",))
    check(
        "custom importer ignored",
        IMPORTER,
        (),
        ("return finder(name)", "return 0"),
        counts=("importer_return",),
    )
    check(
        "custom importer wrong module",
        IMPORTER,
        (),
        ("return finder(name)", "return finder('external')"),
        counts=("importer_operand",),
    )
    check(
        "custom importer shadow",
        IMPORTER,
        (),
        ("from importlib", "from forged"),
        counts=("importer_protocol",),
    )
    check(
        "custom importer signature",
        IMPORTER,
        (),
        ("def custom(name, finder=None):", "def custom(name, required, finder=None):"),
        counts=("failed_binds",),
    )
    check("entrypoint load", ENTRY, target, ("ep.resolve()", "ep.load(False)"))
    check("entrypoint direct", ENTRY, target, ("'invoke=' + symbol", "'invoke=demokit:hit'"))
    check("entrypoint unresolved", ENTRY, (), ("ep.resolve()", "ep"))
    check("entrypoint invalid protocol", ENTRY, (), ("ep.resolve()", "ep.resolve(False)"))
    check("entrypoint bad prefix", ENTRY, (), ("invoke=", "invoke:"))
    check(
        "entrypoint imported from wrong package",
        ENTRY,
        (),
        ("import pkg_resources", "import external as pkg_resources"),
    )
    check("entrypoint noncanonical accessor", ENTRY, (), ("ep.resolve()", "ep.other()"))


def packets():
    goal = {"Widget.__init__"}
    check(
        "direct spacing",
        FORWARD,
        goal,
        ("relay(self.spec, 5, fmt='xml')", "relay(self.spec, *(5,), **{'fmt':'xml'})"),
    )
    check(
        "known tuple",
        FORWARD,
        goal,
        (
            "return relay(self.spec, 5, fmt='xml')",
            "args=(5,)\n        return relay(self.spec, *args, fmt='xml')",
        ),
    )
    check(
        "unknown mapping",
        FORWARD,
        (),
        ("relay(self.spec, 5, fmt='xml')", "relay(self.spec,5,**data)"),
        counts=("unresolved_arity",),
    )
    check(
        "mutable bound mapping",
        FORWARD,
        (),
        (
            "return relay(self.spec, 5, fmt='xml')",
            "k={'fmt':'xml'}\n        return relay(self.spec,5,**k)",
        ),
        counts=("unresolved_arity",),
    )
    check(
        "invalid star string",
        FORWARD,
        (),
        ("relay(self.spec, 5, fmt='xml')", "relay(self.spec,*'x',fmt='xml')"),
    )
    check(
        "invalid keyword expansion",
        FORWARD,
        (),
        ("fmt='xml'", "**{0:'xml'}"),
        counts=("invalid_spread",),
    )
    check("missing pipeline keyword", FORWARD, (), (", fmt='xml'", ""), counts=("failed_binds",))
    check(
        "extra positional",
        FORWARD,
        (),
        ("5, fmt='xml'", "5, 6, fmt='xml'"),
        counts=("failed_binds",),
    )
    check("wrong keyword", FORWARD, (), ("fmt='xml'", "other='xml'"), counts=("failed_binds",))
    check(
        "duplicate keys through separate packs",
        FORWARD,
        (),
        ("fmt='xml'", "fmt='xml',**{'fmt':'x'}"),
        counts=("failed_binds",),
    )
    check(
        "explicit receiver duplication",
        FORWARD,
        (),
        ("fmt='xml'", "fmt='xml',self=4"),
        counts=("failed_binds",),
    )
    check(
        "keyword removal",
        FORWARD,
        (),
        ("return load(symbol)", "k.pop('fmt')\n    return load(symbol)"),
        counts=("mutable_keywords",),
    )
    check(
        "caller and transit disagree",
        FORWARD,
        (),
        ("symbol, *p, **k", "symbol, payload, *p, **k"),
        counts=("failed_binds",),
    )
    check(
        "helper itself has incompatible signature",
        FORWARD,
        (),
        ("symbol, *p, **k", "symbol, *p, extra, **k"),
        counts=("failed_binds",),
    )
    check("constructor metaclass", FORWARD, (), ("class Widget:", "class Widget(metaclass=Meta):"))
    check(
        "constructor custom new",
        FORWARD,
        (),
        ("class Widget:", "class Widget:\n    def __new__(cls,x):\n        return 0"),
    )
    check(
        "only source initializer",
        FORWARD,
        (),
        ("def __init__(self, payload", "def build(self, payload"),
    )
    check(
        "class shadow during initialization",
        FORWARD,
        (),
        ("choice or self.spec", "'elsewhere.invalid'"),
    )
    check(
        "class write replaced",
        FORWARD,
        (),
        ("choice or self.spec", "choice or self.spec\n        self.spec = 'elsewhere.invalid'"),
    )
    check(
        "class field overwritten in separate method",
        FORWARD,
        (),
        (
            "def get(self):",
            "def reset(self):\n        self.spec = 'elsewhere.invalid'\n    def get(self):",
        ),
    )
    check("unrelated class default", FORWARD, (), ("self.spec, 5", "other.spec, 5"))
    check(
        "default argument",
        DIRECT,
        {"hit"},
        ("def drive():", "def drive(name='demokit:hit'):"),
        ("lookup('demokit:hit')", "lookup(name)"),
    )
    check(
        "inconsistent common packet",
        BOUNDARY,
        (),
        ("def bridge(name, *args, **kwargs):", "def bridge(name, *args, filter=None, **kwargs):"),
        counts=("packet_trials", "failed_binds"),
    )
    check(
        "cannot fill posonly with keywords",
        BOUNDARY,
        (),
        ("def outside(*more, **opts):", "def outside(**opts):"),
        (", *more, **opts)", ", **opts)"),
    )
    check(
        "cannot fill kwonly with positional",
        BOUNDARY,
        (),
        ("def outside(*more, **opts):", "def outside(*more):"),
        (", *more, **opts)", ", *more)"),
    )
    check(
        "excluded key is spent",
        BOUNDARY,
        (),
        ("def outside(*more, **opts):", "def outside(*more, filter=None, **opts):"),
        counts=("excluded_key",),
    )
    check(
        "receiver cannot manufacture kw",
        BOUNDARY,
        (),
        (
            "return bridge('demokit.hit', *more, **opts)",
            "return bridge('demokit.hit', *more, bad=True, **opts)",
        ),
    )
    _, s, rows, _ = check("witnessed forwarding", BOUNDARY, {"hit"})
    if rows:
        path = s.full[rows[0]]
        check_case(
            "positive and keyword shape",
            any(z.operation == "positional-witness" and z.symbol == "1" for z in path)
            and any(z.operation == "keywords-witness" and z.symbol == "{filter}" for z in path),
        )
        check_case(
            "common shape explicitly open",
            set(rows[0].gaps)
            >= {"existential-arguments", "open-positional", "open-keywords", "external-entry"},
        )


def registry():
    check("literal key missing", REGISTRY, (), ("pair('r')", "pair('x')"))
    check("wrong alias key", REGISTRY, {"left"}, ("pair('r')", "pair('l')"))
    check(
        "loader keyword alias",
        REGISTRY,
        {"right"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(key,aliases=ROUTES)"),
    )
    check(
        "duplicate alias operands",
        REGISTRY,
        (),
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(key,ROUTES,aliases=ROUTES)"),
        counts=("loader_protocol",),
    )
    check(
        "mapping indexed before loader",
        REGISTRY,
        {"right"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(ROUTES[key])"),
    )
    check(
        "duplicate alias keys rejected", REGISTRY, (), ("'l':'demokit:left'", "'r':'demokit:left'")
    )
    check(
        "registry literal overwritten",
        REGISTRY,
        (),
        ("def choose(key):", "ROUTES['r'] = 'demokit:left'\ndef choose(key):"),
    )
    check(
        "registry copy",
        REGISTRY,
        {"right"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(key, dict(ROUTES))"),
    )
    check("non-selector packet", REGISTRY, (), ("pair('r')", "pair(False)"), limits=DISCOVERY)
    check(
        "empty fallback",
        REGISTRY,
        {"left"},
        ("pair('r')", "pair('')"),
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(key or 'l', ROUTES)"),
    )
    check(
        "known key beats fallback",
        REGISTRY,
        {"right"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(key or 'l', ROUTES)"),
    )
    check("no unpack crossing", REGISTRY, (), ("return choose(tag), 2", "return 2, choose(tag)"))
    check(
        "unpack length conflict",
        REGISTRY,
        (),
        ("return choose(tag), 2", "return choose(tag), 2, 3"),
    )
    future = edit(REGISTRY, ("def use():", "def use(choice):"), ("pair('r')", "pair(choice)"))
    check("unknown selector opt in only", future, ())
    _, _, rows, _ = check("selector refused", future, (), counts=("unresolved_selector",))
    check_case("no unkeyed alternatives", not rows)
    check(
        "physical fallback separated",
        future,
        {"left"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(key or 'l', ROUTES)"),
    )
    check(
        "unwrapped value lost",
        REGISTRY,
        (),
        ("return func(n=size)", "func=other\n    return func(n=size)"),
    )
    check("unsupported helper async", REGISTRY, (), ("def choose(key):", "async def choose(key):"))
    check("wrong holder", LOCAL, (), ("obj.cb(3)", "other.cb(3)"))
    check(
        "reassigned captured handler",
        LOCAL,
        (),
        ("return obj.cb(3)", "obj.cb=other\n    return obj.cb(3)"),
    )
    check(
        "receiver overwritten", LOCAL, (), ("return obj.cb(3)", "obj=other\n    return obj.cb(3)")
    )
    check(
        "incompatible captured handler",
        LOCAL,
        (),
        ("obj.cb(3)", "obj.cb()"),
        counts=("failed_binds",),
    )
    check("wrong collection target", COLLECTION, (), ("for word in", "for other in"))
    check("filtered collection", COLLECTION, (), ("in self.functions]", "in self.functions if ok]"))
    check("collection replacement", COLLECTION, (), ("opts=None", "opts='x'"))


def chains():
    check(
        "short receiver bound",
        REMOTE,
        (),
        limits=Limits(level=2, carriers=2),
        counts=("carrier_limit",),
    )
    check("receiver routes disabled", REMOTE, (), limits=Limits(level=1))
    for label, src, dst in (
        ("parser type", "parser = Reader()", "parser = external"),
        (
            "parser argument",
            "parser.get(default, **kwargs)",
            "parser.get('extern:unknown', **kwargs)",
        ),
        ("parser binder", "parser.get(default, **kwargs)", "parser.get(default)"),
        ("keyword mutation", "kwargs['context'] = {}", "kwargs.update(settings)"),
        ("entrypoint", "return ep.resolve()", "return external"),
        ("holder", "self.handle = handle", "self.other = handle"),
        ("constructor mismatch", "return Registry(fn, units)", "return Registry(fn)"),
        ("payload", "Factory(self)", "Factory(other)"),
        ("delegation", "Parent.__init__(self, registry)", "Parent.__init__(self, other)"),
        ("parent store", "self.registry = registry", "self.registry = other"),
        ("element type", "make_list(Item)", "make_list(Factory)"),
        ("element membership", "items.append(z)", "other.append(z)"),
        ("list update", "items.reverse()", "items.clear()"),
        ("iteration", "for item in self.registry.items", "for item in other.items"),
        ("group source", "item.produce(self)", "item.produce(other)"),
        ("group transport", "job.group = group", "job.group = other"),
        ("job item", "self.item = item", "self.item = other"),
        ("helper", "self.item.hook(self)", "other.hook(self)"),
        ("substitution", "Dispatch(job)", "Dispatch(other)"),
        ("tail write", "self.job = job", "self.job = other"),
        ("tail path", "job.group.registry.handle", "job.group.config.handle"),
        ("tail shape", "handle(a, b)", "handle(a)"),
        ("class decoration", "@functools.total_ordering", "@decorate"),
    ):
        check("sever " + label, REMOTE, (), (src, dst))
    w, s, rows, d = check("long source chain", REMOTE, {"hit"})
    if not rows:
        return
    r = rows[0]
    check_case("long chain compacted", len(r.path) <= 64 < len(s.full[r]))
    check_case("object identity conditional", tier(r) == 2 and "object-activation" in r.gaps)
    check_case("all object writes scoped", sum(x.operation == "carrier-write" for x in r.path) >= 3)
    shifted = make_world(REMOTE, prefix=True)
    remap = match(shifted, set(d))
    check_case(
        "identity survives relocation", len(remap) == 1 and remap[d[0]].statement != r.statement
    )
    check_case("stale committed proof", not match(shifted, {replace(d[0], proof="0" * 64)}))
    check(
        "no hidden evidence on short limit",
        REMOTE,
        (),
        limits=Limits(level=2, path=4),
        counts=("path_limit",),
    )


def mutation():
    goal = {"hit"}
    check(
        "explicit keyword resolver",
        DIRECT,
        goal,
        ("lookup('demokit:hit')", "lookup(name='demokit:hit')"),
    )
    check(
        "capture via generic argument",
        DIRECT,
        goal,
        (
            "    return lookup('demokit:hit')(1, mode=2)",
            "    return relay(lookup('demokit:hit'))\ndef relay(*args):\n    return args[0](1, mode=2)",
        ),
    )
    check(
        "capture via keyword",
        DIRECT,
        goal,
        (
            "    return lookup('demokit:hit')(1, mode=2)",
            "    return relay(cb=lookup('demokit:hit'))\ndef relay(**kw):\n    return kw['cb'](1, mode=2)",
        ),
    )
    check(
        "capture via changed keyword",
        DIRECT,
        (),
        (
            "    return lookup('demokit:hit')(1, mode=2)",
            "    return relay(cb=lookup('demokit:hit'))\ndef relay(**kw):\n    kw['cb']=foreign\n    return kw['cb'](1, mode=2)",
        ),
    )
    check(
        "wrong capture index",
        DIRECT,
        (),
        (
            "    return lookup('demokit:hit')(1, mode=2)",
            "    return relay(None,lookup('demokit:hit'))\ndef relay(*args):\n    return args[0](1, mode=2)",
        ),
    )
    check(
        "wrong capture key",
        DIRECT,
        (),
        (
            "    return lookup('demokit:hit')(1, mode=2)",
            "    return relay(cb=lookup('demokit:hit'))\ndef relay(**kw):\n    return kw['alt'](1, mode=2)",
        ),
    )
    check(
        "overwritten in init", LOCAL, (), ("self.cb = cb", "self.cb = cb\n        self.cb = other")
    )
    check("source list mutation", COLLECTION, (), ("class Run:", "AVAILABLE.clear()\nclass Run:"))
    check(
        "mapping get",
        REGISTRY,
        {"right"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(ROUTES.get(key))"),
    )
    check(
        "mapping get fallback",
        REGISTRY,
        {"left"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(ROUTES.get(key,'demokit:left'))"),
        ("pair('r')", "pair('else')"),
    )
    check(
        "mapping get existing",
        REGISTRY,
        {"right"},
        ("symbol_by_name(key, ROUTES)", "symbol_by_name(ROUTES.get(key,'demokit:left'))"),
    )
    check(
        "registry alias mutation",
        REGISTRY,
        (),
        ("def choose(key):", "alias = ROUTES\nalias['r']='elsewhere.fn'\ndef choose(key):"),
        counts=("table_changed",),
    )
    check(
        "registry changed from helper",
        REGISTRY,
        (),
        ("def choose(key):", "def choose(key):\n    ROUTES['r']='elsewhere.fn'"),
        counts=("table_changed",),
    )
    check(
        "registry explicit overlay",
        REGISTRY,
        (),
        ("def choose(key):", "def choose(key):\n    ROUTES.update({'r':'elsewhere.fn'})"),
        counts=("table_changed",),
    )
    check(
        "registry explicit helper override",
        REGISTRY,
        (),
        (
            "def choose(key):",
            "def changes():\n    return {'r':'elsewhere.fn'}\ndef choose(key):\n    ROUTES.update(changes())",
        ),
    )
    check(
        "registry literal generator override",
        REGISTRY,
        (),
        (
            "def choose(key):",
            "def changes():\n    yield 'r','elsewhere.fn'\ndef choose(key):\n    ROUTES.update(changes())",
        ),
    )
    check(
        "nonmapping interpolation", REMOTE, (), ("kwargs['context'] = {}", "kwargs['context'] = 1")
    )
    check(
        "unknown fallback untrusted", FORWARD, (), ("choice or self.spec", "blocked or self.spec")
    )


def controls():
    prior = set()
    for i in range(3):
        w = make_world(WIRE)
        s = Scanner(w, Limits(level=i))
        rows = s.scan()
        d = verify(w, s, rows)[0]
        check_case("monotone " + str(i), prior <= set(d))
        prior = set(d)
        check_case(
            "focus " + str(i),
            s.scan({rows[0].statement})
            == tuple(x for x in rows if x.statement == rows[0].statement),
        )
        check_case("idempotence " + str(i), s.scan() == rows)
    default = Scanner(make_world(WIRE))
    check_case("default is preferred", default.limits == DISCOVERY)
    check_case("default addresses", set(verify(default.w, default, default.scan())[0]) == prior)
    for kwargs in (
        dict(level=-1),
        dict(level=3),
        dict(level=4),
        dict(path=0),
        dict(path=65),
        dict(depth=-1),
        dict(work=0),
        dict(callers=True),
    ):
        try:
            Scanner(make_world(DIRECT), Limits(**kwargs))
        except ValueError:
            check_case("invalid limit " + str(kwargs), True)
        else:
            check_case("invalid limit " + str(kwargs), False)
    check("early terminator", "def plain():\n    return 1\n", ())
    check("width bound", REGISTRY, (), limits=Limits(level=2, depth=1), counts=("depth_limit",))


def test_symbolic_imports():
    positives()
    resolution()
    packets()
    registry()
    chains()
    mutation()
    controls()
    print("RESULT", len(passed), "passed", len(failed), "failed", dict(sorted(totals.items())))
    if failed:
        raise AssertionError(failed)
