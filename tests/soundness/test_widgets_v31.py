"""Isolated signed-IR coverage of callable fields, protocols and yielded objects."""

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
from pythonstan.tcb_core.gates.indirection_v31.widgets_v31 import (
    CHANNEL,
    DISCOVERY,
    Limits,
    Scanner,
    Step,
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


FIELD = """class Formatter:
    def __call__(self, source, **flags):
        return source.read()

class Item:
    display = Formatter()
    def run(self):
        return self.display(self)
    def read(self):
        return 'sample'
"""

LOCAL = (
    FIELD
    + """
def process():
    item = Item()
    return item.run()
"""
)

PARAMETER = """class Transformer:
    def __call__(self, document, **opts):
        return document.summary()
class Document:
    transform = Transformer()
    def summary(self):
        return 'sample'
def route(value, **attrs):
    return value.transform(value, **attrs)
"""

CAPTURE = """class Apply:
    def __call__(self, callback, *rest):
        return callback(*rest)
class Action:
    runner = Apply()
    def repeat(self):
        return self.runner(self.finish, 1)
    def finish(self, task):
        return task
"""

MANAGER = """class Processor:
    def __call__(self, value, **flags):
        return value.result()

class Gateway:
    def dispatch(self, obj, opts):
        opts = {clean(k): v for k, v in opts.items()}
        extra = getattr(obj, "custom", None)
        if extra is not None:
            opts = dict(extra, **opts)
        return obj.action(obj, **opts)

_default = Gateway()
class Container:
    def __init__(self, payload, gate=_default):
        self.route = gate

class Parent:
    def __new__(cls, *args, **kw):
        if 'carrier' in kw:
            return super().__new__(cls)
        else:
            return Deferred(cls, args, kw)
    def __init__(self, carrier=None, override=None, extra=None):
        if carrier is not None:
            self.gateway = carrier.route
        else:
            raise ValueError()
        self.custom = extra
        if override is not None:
            self.action = override
    def execute(self):
        return self()
    def __call__(self, **options):
        return self.gateway.dispatch(self, options)
class Report(Parent):
    action = Processor()
    def result(self):
        return 'sample'
"""

PARENT = """class Parent:
    def __call__(self, source, **options):
        if 'value' not in options:
            options['value'] = source.default()
        return source.finish()

class Child(Parent):
    def __call__(self, source, **options):
        options.setdefault('other', 'x')
        return super().__call__(source, **options)
class Subject:
    action = Child()
    def activate(self):
        return self.action(self)
    def default(self):
        return None
    def finish(self):
        return 'sample'
"""

PACKAGE = {
    "src.toolbox.draw": """__all__ = ('Formatter',)
class Formatter:
    def __call__(self, source, **opts):
        return source.read()
""",
    "src.toolbox.export": "from toolbox.draw import *\n",
    "src.toolbox.base": """class Base:
    def run(self):
        return self.display(self)
""",
    "src.toolbox.item": """from toolbox import export
from toolbox.base import Base
class Item(Base):
    display = export.Formatter()
    def read(self):
        return 'ok'
""",
}


def verify(w, s, rows):
    directions = []
    histogram = Counter()
    assert s.stats["native_binds"] == s.stats["native_success"] + s.stats["failed_binds"]
    assert s.stats["enumerated"] == s.stats["fully_shaped"] + s.stats["existential"]
    for row in rows:
        ops = [z.operation for z in row.path]
        assert routes.reason(w, row) is None and routes.signed_target(row)
        assert row.path[-1] == Step("bind", row.statement, row.target)
        assert row.gaps and row.level == "structural"
        assert len(row.path) <= 64 and len(row.path) == len(set(row.path))
        assert isinstance(w.layout[row.statement][1], ir.IRCallStmt)
        assert not {"unknown-unpack", "empty-unpack"} & set(row.gaps)
        assert {"class-field", "handler-constructor", "handler-load", "bind"} <= set(ops)
        full = s.full[row]
        assert row.path[-1] == full[-1]
        assert all(z.site in w.layout for z in full)
        assert all(z in row.path for z in full if z.operation == "bind")
        if tier(row) == 0:
            assert "local-constructor" in ops and "external-owner" not in row.gaps
        elif tier(row) == 1:
            assert {"entry-template", "owner-template", "entry-shape"} <= set(ops)
        elif tier(row) == 2:
            assert {"parameter-template", "owner-template", "entry-shape"} <= set(ops)
        assert ("existential-arguments" in row.gaps) == bool(
            {"keyword-witness", "mapping-template", "positional-witness"} & set(ops)
        )
        if "external-carrier" in row.gaps:
            assert {"carrier-template", "carrier-store", "default-formal", "default-constructor"} <= set(
                ops
            )
        d, steps = routes.identify(w, CHANNEL, row)
        q = d.query()
        assert q.members == ("path=" + CHANNEL, "target=" + d.target, "trace=" + d.proof)
        assert q.subject == ".".join(map(str, row.span))
        if CHANNEL in routes.FAMILIES:
            assert routes.Direction.request(q) == d
        assert s.origins[identity(row)]
        histogram.update(ops)
        directions.append(d)
    assert len(directions) == len(set(directions))
    return directions, dict(sorted(histogram.items()))


def match(w, addresses, limits=DISCOVERY):
    focus = routes._focus(w, addresses)
    s = Scanner(w, limits)
    rows = s.scan(focus)
    valid = verify(w, s, rows)[0]
    return {x: r for x, r in zip(valid, rows, strict=True) if x in addresses}


passed = []
problems = []
counts = Counter()
LOCAL_LIMIT = Limits()
EXTERNAL = Limits(templates=2)
REGULAR = {"Formatter.__call__", "Item.read"}
BRIDGE = {"Parent.__call__", "Gateway.dispatch", "Processor.__call__", "Report.result"}
PARENT_CALLS = {"Parent.__call__", "Child.__call__", "Subject.default", "Subject.finish"}


def record_check(label, ok):
    if ok:
        passed.append(label)
    else:
        print("FAIL", label, flush=True)
        problems.append(label)


def edit(src, *changes):
    for a, b in changes:
        assert src.count(a) == 1, (a, src.count(a))
        src = src.replace(a, b)
    return src


def check(label, scope, want, *changes, limits=DISCOVERY, min_hits=(), tainted=()):
    src = edit(scope, *changes) if changes else scope
    w = make_world(src, tainted=tainted)
    s = Scanner(w, limits)
    rows = s.scan()
    d, _ = verify(w, s, rows)
    counts.update(s.stats)
    observed = {".".join(x.target.split(".")[-2:]) for x in rows}
    ok = observed == set(want) and all(s.stats[k] for k in min_hits)
    if not ok:
        print("Expected", sorted(want), "got", sorted(observed), dict(s.stats), flush=True)
    record_check(label, ok)
    return w, s, rows, d


def positive_cases():
    w, s, rows, d = check("local allocation", LOCAL, {*REGULAR, "Item.run"}, limits=LOCAL_LIMIT)
    record_check(
        "local activation retained", all(tier(r) == 0 and "external-owner" not in r.gaps for r in rows)
    )
    _, _, other, _ = check(
        "templates preserve local addresses", LOCAL, {*REGULAR, "Item.run"}, limits=EXTERNAL
    )
    record_check("prefer local proof", other == rows)
    check("no external entry by default", FIELD, (), limits=LOCAL_LIMIT)
    w, s, rows, d = check("owner template", FIELD, REGULAR)
    record_check(
        "owner template conditional", all(tier(r) == 1 and "external-entry" in r.gaps for r in rows)
    )
    record_check("single-use", s.finished)
    try:
        s.scan()
    except RuntimeError:
        passed.append("single invocation enforced")
    else:
        problems.append("accepted duplicate")
    check("bare parameter excluded", PARAMETER, ())
    _, s, rows, _ = check(
        "external parameter template",
        PARAMETER,
        {"Transformer.__call__", "Document.summary"},
        limits=EXTERNAL,
    )
    record_check(
        "explicit parameter and open packet",
        all(tier(r) == 2 and "existential-arguments" in r.gaps for r in rows),
    )
    record_check(
        "nonempty common completion", {v.keys for v in s.witnesses.values()} == {("_external_argument",)}
    )
    _, s, rows, _ = check("bound method callback", CAPTURE, {"Apply.__call__", "Action.finish"})
    record_check(
        "capture transported",
        any(
            r.family == "field_capture"
            and {"capture", "invoke-capture", "tuple-expansion"} <= {z.operation for z in r.path}
            for r in rows
        ),
    )
    w, s, rows, d = check("carrier via default", MANAGER, BRIDGE)
    required = {
        "carrier-store",
        "default-constructor",
        "default-formal",
        "default-load",
        "guarded-new",
        "initializer-template",
        "instance-store",
        "handler-load",
        "empty-projection",
        "mapping-expansion",
    }
    record_check(
        "physical carrier steps", all(required <= {z.operation for z in s.full[r]} for r in rows)
    )
    record_check("explicit wrapper packet", all("existential-arguments" not in r.gaps for r in rows))
    check("super method", PARENT, PARENT_CALLS)
    check("authenticated module aliases", PACKAGE, REGULAR)
    return w, s, rows, d


def controls():
    check(
        "missing required constructor",
        FIELD,
        (),
        ("class Formatter:", "class Formatter:\n    def __init__(self, required):pass"),
        min_hits=("failed_binds",),
    )
    check(
        "invalid call arity",
        FIELD,
        (),
        ("self.display(self)", "self.display(self, 1)"),
        min_hits=("failed_binds",),
    )
    check(
        "duplicate actual keyword",
        FIELD,
        (),
        ("self.display(self)", "self.display(self, source=1)"),
        min_hits=("failed_binds",),
    )
    check(
        "missing callback argument",
        FIELD,
        {"Formatter.__call__"},
        ("def read(self):", "def read(self, req):"),
        min_hits=("failed_binds",),
    )
    check(
        "static callback excluded",
        FIELD,
        {"Formatter.__call__"},
        ("    def read", "    @staticmethod\n    def read"),
    )
    check(
        "property callback excluded",
        FIELD,
        {"Formatter.__call__"},
        ("    def read", "    @property\n    def read"),
    )
    check(
        "ambiguous field",
        FIELD,
        (),
        ("    display = Formatter()", "    display = Formatter()\n    display = 0"),
    )
    check(
        "foreign reassignment",
        FIELD,
        (),
        (
            "        return self.display(self)",
            "        self.display = unknown\n        return self.display(self)",
        ),
    )
    check(
        "initializer override",
        FIELD,
        (),
        ("class Item:", "class Item:\n    def __init__(self): self.display = None"),
    )
    check("decorated owner", FIELD, (), ("class Item:", "@wrapped\nclass Item:"))
    check(
        "descriptor",
        FIELD,
        (),
        ("class Formatter:", "class Formatter:\n    def __get__(self, inst, cls): pass"),
    )
    check(
        "custom call allocation",
        FIELD,
        (),
        ("class Formatter:", "class Formatter:\n    def __new__(cls): return 3"),
    )
    check("wrong receiver", FIELD, (), ("self.display(self)", "other.display(self)"))
    check("wrong payload", FIELD, {"Formatter.__call__"}, ("self.display(self)", "self.display(None)"))
    check(
        "reassigned callback",
        FIELD,
        {"Formatter.__call__"},
        ("return source.read()", "source = other\n        return source.read()"),
    )
    check(
        "unrelated lexical name",
        FIELD,
        {"Formatter.__call__"},
        ("return source.read()", "return someone.read()"),
    )
    check(
        "wrong alias",
        CAPTURE,
        {"Apply.__call__"},
        ("        return callback(*rest)", "        callback = None\n        return callback(*rest)"),
    )
    check(
        "callback missing argument",
        CAPTURE,
        {"Apply.__call__"},
        ("self.finish, 1", "self.finish"),
        min_hits=("failed_binds",),
    )
    check(
        "unknown positional pack",
        CAPTURE,
        (),
        ("self.finish, 1", "self.finish, *items"),
        min_hits=("unresolved_arity",),
    )
    check(
        "alias field",
        FIELD,
        REGULAR,
        ("return self.display(self)", "fn = self.display\n        return fn(self)"),
    )
    check(
        "alias owner",
        FIELD,
        REGULAR,
        ("return self.display(self)", "x = self\n        return x.display(x)"),
    )
    check(
        "shadowed alias",
        FIELD,
        (),
        (
            "return self.display(self)",
            "fn = self.display\n        fn = external\n        return fn(self)",
        ),
    )
    check(
        "dead dispatch",
        FIELD,
        (),
        ("return self.display(self)", "if False:\n            return self.display(self)"),
    )
    check(
        "dead callback",
        FIELD,
        {"Formatter.__call__"},
        ("return source.read()", "return 1\n        return source.read()"),
    )
    check(
        "wrong owner write", MANAGER, (), ("self.gateway = carrier.route", "self.unused = carrier.route")
    )
    check("wrong carrier write", MANAGER, (), ("self.route = gate", "self.unused = gate"))
    check("wrong carrier read", MANAGER, (), ("carrier.route", "carrier.different"))
    check(
        "unbound field when no admissible carrier",
        MANAGER,
        (),
        ("if 'carrier' in kw:", "if 'other' in kw:"),
    )
    check("unsupported allocator", MANAGER, (), ("return super().__new__(cls)", "return another(cls)"))
    check(
        "reassigned provider",
        MANAGER,
        (),
        ("_default = Gateway()", "_default = Gateway()\n_default = None"),
    )
    check(
        "missing manager operand",
        MANAGER,
        (),
        ("def dispatch(self, obj, opts):", "def dispatch(self, obj, opts, flags):"),
        min_hits=("failed_binds",),
    )
    check(
        "misrouted manager operand",
        MANAGER,
        (),
        ("self.gateway.dispatch(self, options)", "self.gateway.dispatch(options, self)"),
    )
    check(
        "invalid manager keyword",
        MANAGER,
        (),
        ("self.gateway.dispatch(self, options)", "self.gateway.dispatch(self, options, obj=self)"),
        min_hits=("failed_binds",),
    )
    check(
        "blocked provider class",
        MANAGER,
        (),
        ("class Gateway:", "class Gateway:\n    def __init__(self, token):pass"),
        min_hits=("failed_binds",),
    )
    check(
        "bad host operand",
        MANAGER,
        (),
        ("self.gateway.dispatch(self, options)", "self.gateway.dispatch(None, options)"),
    )
    check(
        "empty projection requires empty input",
        MANAGER,
        (),
        ("return self()", "return self(a=1)"),
        ("def __call__(self, **options):", "def __call__(self, **options):\n        options['a']=1"),
    )
    check("shadowed super", PARENT, {"Child.__call__"}, ("class Parent:", "super = fake\nclass Parent:"))
    check(
        "invalid parent shape",
        PARENT,
        {"Child.__call__"},
        ("super().__call__(source, **options)", "super().__call__(source, source, **options)"),
        min_hits=("failed_binds",),
    )
    check(
        "explicit branch excludes callback",
        PARENT,
        PARENT_CALLS - {"Subject.default"},
        ("options.setdefault('other', 'x')", "options['value'] = False"),
    )
    check(
        "opaque packet",
        PARENT,
        {"Child.__call__"},
        ("options.setdefault('other', 'x')", "options.update(unknown)"),
    )
    check(
        "unproven keyword expansion", FIELD, (), ("self.display(self)", "self.display(self, **options)")
    )
    check("tainted root", FIELD, (), tainted=("demokit",))
    check("tainted wildcard provider", PACKAGE, (), tainted=("src.toolbox.draw",))
    check(
        "wrong export",
        {
            **PACKAGE,
            "src.toolbox.draw": PACKAGE["src.toolbox.draw"].replace("('Formatter',)", "('Other',)"),
        },
        (),
    )
    check(
        "ambiguous wildcard",
        {**PACKAGE, "src.toolbox.export": PACKAGE["src.toolbox.export"] + "from other import *\n"},
        (),
    )
    check("collision", {**PACKAGE, "toolbox.draw": PACKAGE["src.toolbox.draw"]}, ())
    check("no lexical fallback", {**PACKAGE, "src.toolbox.export": "pass\n"}, ())


def identities(w, s, rows, d):
    shifted = make_world(MANAGER, prefix=True)
    recovered = match(shifted, d)
    record_check("stable directions after unrelated renumbering", set(recovered) == set(d))
    record_check(
        "changed physical statement IDs",
        all(r.statement != recovered[key].statement for r, key in zip(rows, d, strict=True)),
    )
    record_check("fresh scan deterministic", Scanner(w, DISCOVERY).scan() == rows)
    record_check("empty focus", Scanner(w, DISCOVERY).scan(()) == ())
    for sid in {r.statement for r in rows}:
        target = tuple(r for r in rows if r.statement == sid)
        record_check("focus " + str(sid), Scanner(w, DISCOVERY).scan((sid,)) == target)
    for name, val in (
        ("proof", "0" * 64),
        ("channel", "alternate"),
        ("target", "demokit.Parent.execute"),
        ("span", (1, 1, 1, 2)),
        ("host", "demokit.Report.result"),
    ):
        record_check("reject altered " + name, not match(w, [replace(d[0], **{name: val})]))
    altered = make_world(MANAGER.replace("self.route = gate", "self.other = gate"))
    record_check("reject stale manager", not match(altered, d))
    check("path limit", MANAGER, (), limits=Limits(templates=1, path=3), min_hits=("path_limit",))
    check(
        "operation limit",
        MANAGER,
        (),
        limits=Limits(templates=1, operations=1),
        min_hits=("operation_limit",),
    )
    check("depth limit", MANAGER, (), limits=Limits(templates=1, depth=1), min_hits=("depth_limit",))
    for k, v in (
        ("templates", -1),
        ("templates", 3),
        ("templates", True),
        ("path", 65),
        ("width", 0),
        ("arity", 0),
    ):
        try:
            Limits(**{k: v})
        except ValueError:
            passed.append("invalid bound " + k)
        else:
            problems.append("bound " + k)


def advanced():
    check(
        "class field replaced after declaration",
        FIELD + "\nItem.display=other\n",
        (),
        min_hits=("replaced_class_field",),
    )
    check(
        "class alias overwrite",
        FIELD + "\nAnother=Item\nAnother.display=other\n",
        (),
        min_hits=("replaced_class_field",),
    )
    check(
        "real manager on owner",
        FIELD,
        {"Router.apply", "Formatter.__call__", "Item.read"},
        (
            "class Item:",
            "class Router:\n    def apply(self, o):return o.display(o)\nclass Item:\n    def __init__(self):self.router=Router()",
        ),
        ("return self.display(self)", "return self.router.apply(self)"),
    )
    local = PARAMETER + "\ndef launch():\n    item=Document()\n    return route(item)\n"
    _, s, rows, _ = check(
        "module function on real local",
        local,
        {"demokit.route", "Transformer.__call__", "Document.summary"},
        limits=LOCAL_LIMIT,
    )
    record_check(
        "local parameter has no template",
        all(not tier(r) and "external-entry" not in r.gaps for r in rows),
    )
    check(
        "module parameter rebound",
        local,
        (),
        ("    return value.transform", "    value=external\n    return value.transform"),
        limits=LOCAL_LIMIT,
    )
    check(
        "bad free arity",
        local,
        (),
        ("return route(item)", "return route(item,item)"),
        limits=LOCAL_LIMIT,
        min_hits=("failed_binds",),
    )
    check(
        "shadowed free function",
        local,
        (),
        ("    item=Document()", "    route = external\n    item=Document()"),
        limits=LOCAL_LIMIT,
    )
    check(
        "free call in owner method",
        PARAMETER,
        {"demokit.route", "Transformer.__call__", "Document.summary"},
        (
            "    transform = Transformer()",
            "    transform = Transformer()\n    def deliver(self):return route(self)",
        ),
    )
    check(
        "manager local constructed",
        FIELD
        + """
class Router:
    def apply(self, obj):
        return obj.display(obj)
def go():
    x=Item()
    renderer=Router()
    return renderer.apply(x)
""",
        {"Router.apply", "Formatter.__call__", "Item.read"},
        limits=LOCAL_LIMIT,
    )
    cross = edit(
        LOCAL,
        ("def run(self):", "def run(self, other):"),
        ("self.display(self)", "self.display(other)"),
        ("return item.run()", "spare=Item()\n    return item.run(spare)"),
    )
    check(
        "distinct same-class instance",
        cross,
        {"Item.run", "Formatter.__call__"},
        limits=LOCAL_LIMIT,
        min_hits=("wrong_callback_owner",),
    )
    check(
        "same instance parameter",
        cross,
        {"Item.run", "Formatter.__call__", "Item.read"},
        ("item.run(spare)", "item.run(item)"),
        limits=LOCAL_LIMIT,
    )
    check(
        "wrong arity on local constructor",
        LOCAL,
        (),
        ("item = Item()", "item = Item(1)"),
        limits=LOCAL_LIMIT,
    )
    check(
        "callable through local alias",
        FIELD,
        REGULAR,
        (
            "return self.display(self)",
            "fn = self.display\n        other = fn\n        return other(self)",
        ),
    )
    check(
        "explicit tuple expansion",
        CAPTURE,
        {"Apply.__call__", "Action.finish"},
        ("self.finish, 1", "self.finish, *(1,)"),
    )
    check(
        "extra positional pack",
        CAPTURE,
        {"Apply.__call__"},
        ("self.finish, 1", "self.finish, *(1,2)"),
        min_hits=("failed_binds",),
    )
    check(
        "replaced first formal",
        CAPTURE,
        (),
        ("return self.runner", "self = different\n        return self.runner"),
    )
    _, s, rows, _ = check(
        "required residual",
        PARAMETER,
        {"Transformer.__call__", "Document.summary"},
        ("self, document, **opts", "self, document, *, permit"),
        limits=EXTERNAL,
        min_hits=("failed_binds", "open_conflict_rejected"),
    )
    record_check(
        "single required witness",
        {v.keys for v in s.witnesses.values()} == {("permit",)}
        and all("open-keywords" in r.gaps for r in rows),
    )
    _, s, rows, _ = check(
        "no extra residual",
        PARAMETER,
        {"Transformer.__call__", "Document.summary"},
        ("self, document, **opts", "self, document"),
        limits=EXTERNAL,
        min_hits=("failed_binds",),
    )
    record_check(
        "empty witness remains existential",
        {v.keys for v in s.witnesses.values()} == {()}
        and all("existential-arguments" in r.gaps for r in rows),
    )
    check(
        "required key consumed",
        PARAMETER,
        (),
        ("self, document, **opts", "self, document, *, permit"),
        ("value, **attrs):", "value, permit=None, **attrs):"),
        limits=EXTERNAL,
        min_hits=("excluded_key",),
    )
    check(
        "required positional only",
        PARAMETER,
        (),
        ("self, document, **opts", "self, document, compulsory, /, **opts"),
        limits=EXTERNAL,
        min_hits=("failed_binds",),
    )
    check(
        "packet limit",
        PARAMETER,
        (),
        ("self, document, **opts", "self, document, *, permit"),
        limits=Limits(templates=2, packets=1),
        min_hits=("packet_limit",),
    )
    check(
        "field keyword collision",
        PARAMETER,
        (),
        ("value.transform(value, **attrs)", "value.transform(value, document=1, **attrs)"),
        limits=EXTERNAL,
        min_hits=("failed_binds",),
    )
    check(
        "field mutation before call",
        PARAMETER,
        (),
        ("return value.transform", "attrs.update(unknown)\n    return value.transform"),
        limits=EXTERNAL,
        min_hits=("mutated_packet",),
    )
    check("blocked mutable default", MANAGER, (), ("gate=_default", "gate={}"))
    check("carrier assignment mismatch", MANAGER, (), ("self.route = gate", "self.route = payload"))
    check(
        "unsupported class new signature",
        MANAGER,
        (),
        ("cls, *args, **kw", "cls"),
        min_hits=("failed_binds",),
    )
    check(
        "super loop forbidden",
        MANAGER,
        (),
        ("return super().__new__(cls)", "return super().__new__(unrelated)"),
    )
    check(
        "wrong handler lookup conditional",
        MANAGER,
        (),
        ("if override is not None:", "if override is None:"),
    )
    check(
        "manager shadowed by unrelated name",
        MANAGER,
        (),
        ("return self.gateway.dispatch(self, options)", "return other.gateway.dispatch(self, options)"),
    )
    check(
        "receiver callback renamed",
        CAPTURE,
        {"Apply.__call__", "Action.finish"},
        ("callback, *rest", "other, *rest"),
        ("callback(*rest)", "other(*rest)"),
    )
    check(
        "wrong alias copy",
        CAPTURE,
        {"Apply.__call__"},
        ("return callback(*rest)", "fn=callback\n        fn=foreign\n        return fn(*rest)"),
    )
    check(
        "late parent keyword collision",
        PARENT,
        {"Child.__call__"},
        ("options.setdefault('other', 'x')", "options.setdefault('source','x')"),
        min_hits=("failed_binds",),
    )
    check(
        "nonmapping protocol",
        PARAMETER,
        (),
        ("return value.transform(value, **attrs)", "return value.transform(value, **(1,2))"),
        limits=EXTERNAL,
    )
    check(
        "no wildcard export tuple",
        {**PACKAGE, "src.toolbox.draw": PACKAGE["src.toolbox.draw"].split("\n", 1)[1]},
        (),
    )
    check(
        "override through inherited declaration",
        FIELD
        + """
class Modified(Item):
    def read(self):
        return 'changed'
""",
        {*REGULAR, "Modified.read"},
    )
    check(
        "shadow inherited declaration",
        FIELD
        + """
class Modified(Item):
    display=None
    def read(self):
        return 'changed'
""",
        REGULAR,
    )


ELEMENT = """class Outer:
    def __call__(self, subject):
        for member in subject:
            member()
class Inner:
    def __call__(self, value):
        return value.finish()
class Owner:
    action = Outer()
    second = Inner()
    class Item:
        def __init__(self, op):
            self.handle = op
        def __call__(self):
            return self.handle(self)
        def finish(self):
            return 'ready'
    def __iter__(self):
        kwargs = dict(op=self.second)
        child = self.Item(**kwargs)
        yield child
    def send(self):
        return self.action(self)
"""


def element_cases():
    initial = {"Outer.__call__"}
    full = {*initial, "Inner.__call__", "Item.__call__", "Item.finish"}
    check("iteration opt in", ELEMENT, initial, limits=Limits(templates=1))
    _, s, rows, _ = check("two physical fields plus generated member", ELEMENT, full)
    required = {
        "iterator",
        "iterator-bind",
        "handler-load",
        "element-constructor",
        "instance-store",
        "yield",
        "consumer-next",
        "consumer-copy",
    }
    record_check(
        "yield and capture trace",
        all(
            required <= {z.operation for z in s.full[r]}
            for r in rows
            if r.family == "field_element_call"
        ),
    )
    record_check(
        "two class writes", any(sum(z.operation == "class-field" for z in r.path) == 2 for r in rows)
    )
    record_check(
        "element receiver bound",
        any(r.family == "field_callback" and r.target.endswith("Item.finish") for r in rows),
    )
    check("wrong yielded object", ELEMENT, initial, ("yield child", "yield self"))
    check("yield from unsupported", ELEMENT, initial, ("yield child", "yield from child"))
    check("missing secondary class field", ELEMENT, initial, ("second = Inner()", "second = external"))
    check(
        "wrong nested packet",
        ELEMENT,
        initial,
        ("dict(op=self.second)", "dict(factory=self.second)"),
        min_hits=("failed_binds",),
    )
    check(
        "missing nested operand",
        ELEMENT,
        initial,
        ("self.Item(**kwargs)", "self.Item()"),
        min_hits=("failed_binds",),
    )
    check("wrong inner store", ELEMENT, initial, ("self.handle = op", "self.other = op"))
    check("unrelated inner store", ELEMENT, initial, ("self.handle = op", "self.handle = foreign"))
    check("wrong element input", ELEMENT, initial, ("member()", "member(0)"), min_hits=("failed_binds",))
    check("replaced child", ELEMENT, initial, ("yield child", "child = stale\n        yield child"))
    check(
        "replaced child action",
        ELEMENT,
        initial,
        ("yield child", "child.handle = stale\n        yield child"),
    )
    check("wrong iteration source", ELEMENT, initial, ("member in subject", "member in other"))
    check(
        "replaced loop variable", ELEMENT, initial, ("member()", "member = other\n            member()")
    )
    check(
        "callback through actual helper",
        FIELD,
        {*REGULAR, "Item.helper"},
        ("def read(self):", "def helper(self):pass\n    def read(self):"),
        ("return 'sample'", "return self.helper()"),
    )
    check(
        "callback helper opt-in",
        FIELD,
        REGULAR,
        ("def read(self):", "def helper(self):pass\n    def read(self):"),
        ("return 'sample'", "return self.helper()"),
        limits=Limits(templates=1),
    )
    check(
        "helper wrong receiver",
        FIELD,
        REGULAR,
        ("def read(self):", "def helper(self):pass\n    def read(self):"),
        ("return 'sample'", "return other.helper()"),
    )
    check(
        "callback skipped branch",
        FIELD,
        REGULAR,
        ("def read(self):", "def helper(self):pass\n    def read(self):"),
        ("return 'sample'", "if False:return self.helper()"),
    )
    check(
        "callback invalid helper shape",
        FIELD,
        REGULAR,
        ("def read(self):", "def helper(self, arg):pass\n    def read(self):"),
        ("return 'sample'", "return self.helper()"),
        min_hits=("failed_binds",),
    )
    loop = edit(
        FIELD,
        ("return source.read()", "for value in source.read():pass"),
        ("    def read(self):", "    def helper(self):pass\n    def read(self):"),
        ("return 'sample'", "yield self.helper()"),
    )
    check("consumed generator callback", loop, {*REGULAR, "Item.helper"})
    check(
        "uncalled generator body",
        loop,
        REGULAR,
        ("for value in source.read():pass", "return source.read()"),
    )
    check("invalid handler assignment", ELEMENT, initial, ("self.handle = op", "self.handle = None"))
    check("method never invokes child", ELEMENT, initial, ("member()", "other()"))
    for key in ("elements", "callbacks"):
        try:
            Limits(**{key: 2})
        except ValueError:
            passed.append("invalid bound " + key)
        else:
            problems.append("limit " + key)


def positional_cases():
    open_args = edit(
        FIELD,
        ("def run(self):", "def run(self, *extras):"),
        ("self.display(self)", "self.display(self, *extras)"),
    )
    _, s, rows, _ = check("zero residual positional", open_args, REGULAR, min_hits=("failed_binds",))
    record_check(
        "zero positional shape conditional",
        {v.positional for v in s.witnesses.values()} == {0}
        and all("open-positional" in r.gaps for r in rows),
    )
    _, s, rows, _ = check(
        "required external positional",
        open_args,
        REGULAR,
        ("self, source, **flags", "self, source, required, /"),
    )
    record_check(
        "nonempty positional shape conditional",
        {v.positional for v in s.witnesses.values()} == {1}
        and all("open-positional" in r.gaps for r in rows),
    )
    _, s, rows, _ = check(
        "two required positional",
        open_args,
        REGULAR,
        ("self, source, **flags", "self, source, a, b"),
        min_hits=("failed_binds",),
    )
    record_check("two external positions", {v.positional for v in s.witnesses.values()} == {2})
    check(
        "unsupported open positional",
        open_args,
        (),
        ("self, source, **flags", "self, source, a, b, c, d"),
        min_hits=("failed_binds",),
    )
    both = edit(
        open_args,
        ("self, *extras):", "self, *extras, **flags):"),
        ("self.display(self, *extras)", "self.display(self, *extras, **flags)"),
        ("self, source, **flags", "self, source, value, *, option"),
    )
    _, s, rows, _ = check("joint pack completion", both, REGULAR, min_hits=("failed_binds",))
    record_check(
        "same positional and keyword witness",
        all((v.positional, v.keys) == (1, ("option",)) for v in s.witnesses.values())
        and all({"open-positional", "open-keywords"} <= set(r.gaps) for r in rows),
    )
    check(
        "explicit duplicate regardless of residual",
        both,
        (),
        ("self.display(self, *extras, **flags)", "self.display(self, *extras, source=self, **flags)"),
        min_hits=("failed_binds",),
    )
    concrete = LOCAL.replace("def run(self):", "def run(self, *extras, **opts):").replace(
        "self.display(self)", "self.display(self, *extras, **opts)"
    )
    _, s, rows, _ = check(
        "explicit no extra packet", concrete, {*REGULAR, "Item.run"}, limits=LOCAL_LIMIT
    )
    record_check(
        "concrete empty tuple and map remain concrete",
        not s.stats["existential"] and all("existential-arguments" not in r.gaps for r in rows),
    )
    check(
        "dynamic caller expansion",
        concrete,
        (),
        ("return item.run()", "return item.run(*external, **unknown)"),
        limits=LOCAL_LIMIT,
        min_hits=("unresolved_arity",),
    )
    check(
        "untrusted external initializer",
        FIELD,
        (),
        ("class Item:", "class Item:\n    def __init__(self): self.display = other"),
    )
    check(
        "mapping escape",
        PARENT,
        {"Child.__call__"},
        ("options.setdefault('other', 'x')", "mutate(options)"),
        min_hits=("escaped_mapping",),
    )
    check(
        "nonliteral mapping mutation",
        PARENT,
        {"Child.__call__"},
        ("options.setdefault('other', 'x')", "options[key]='value'"),
        min_hits=("mutated_packet",),
    )
    check(
        "unsupported explicit mapping key",
        PARENT,
        {"Child.__call__"},
        ("super().__call__(source, **options)", "super().__call__(source, **{42:'value'})"),
    )
    check(
        "opaque keyword mutation before parent",
        PARENT,
        {"Child.__call__"},
        ("options.setdefault('other', 'x')", "options |= external"),
    )


def tamper_cases():
    def altered(src, host, locate, change):
        w = make_world(src)
        u = w.keys["demokit." + host][0]
        targets = [st for st in u.stmts if locate(st)]
        assert len(targets) == 1, (host, targets)
        obj = targets[0]
        updated = replace(u, stmts=tuple(change(s) if s is obj else s for s in u.stmts))
        return type(w)(w.lens, {**w.units, u.scope_id: updated}, w.tainted)

    iscall = lambda t: isinstance(t, ir.IRCallStmt)
    bad = altered(FIELD, "Item.run", iscall, lambda s: replace(s, pos_args=(("other", False),)))
    record_check("reject mismatched operand SSA", not Scanner(bad, DISCOVERY).scan())
    bad = altered(
        FIELD, "Item.run", lambda t: isinstance(t, ir.IRLoadAttr), lambda s: replace(s, base_var="other")
    )
    record_check("reject changed attribute base", not Scanner(bad, DISCOVERY).scan())
    bad = altered(FIELD, "Item", iscall, lambda s: replace(s, target="different"))
    record_check("reject mismatched class field", not Scanner(bad, DISCOVERY).scan())
    bad = altered(
        MANAGER,
        "Parent.__new__",
        lambda t: isinstance(t, ir.IRAssignConst) and t.lit_val == "carrier",
        lambda s: replace(s, lit_val="wrong"),
    )
    record_check("reject stale allocation guard", not Scanner(bad, DISCOVERY).scan())
    bad = altered(
        MANAGER,
        "Container.__init__",
        lambda t: isinstance(t, ir.IRStoreAttr),
        lambda s: replace(s, value_var="unrelated"),
    )
    record_check("reject stale carrier store", not Scanner(bad, DISCOVERY).scan())
    bad = altered(
        MANAGER,
        "Gateway.dispatch",
        lambda t: iscall(t) and any(x[0] is None for x in t.kw_args) and t.func_var != "dict",
        lambda s: replace(s, kw_args=((None, "wrong"),)),
    )
    record_check("reject stale mapping expansion", not Scanner(bad, DISCOVERY).scan())
    bad = altered(
        ELEMENT,
        "Owner.__iter__",
        lambda t: isinstance(t, ir.IRYieldStmt),
        lambda s: replace(s, yielded_var="other"),
    )
    rows = Scanner(bad, DISCOVERY).scan()
    record_check("reject mismatched generator transfer", {r.family for r in rows} == {"field_callable"})
    w = make_world(FIELD)
    u = w.keys["demokit.Item.run"][0]
    hidden = replace(u, compiler_only_dispatch_ids=frozenset(s.stmt_id for s in u.stmts if iscall(s)))
    w2 = type(w)(w.lens, {**w.units, u.scope_id: hidden}, w.tainted)
    record_check("hidden synthetic call cannot be an endpoint", not Scanner(w2, DISCOVERY).scan())
    check("explicit setattr blocks field", FIELD + "\nsetattr(Item, 'display', external)\n", ())
    check("explicit delattr blocks field", FIELD + "\ndelattr(Item, 'display')\n", ())


def test_widget_routes():
    passed.clear()
    counts.clear()
    problems.clear()
    result = positive_cases()
    controls()
    advanced()
    positional_cases()
    tamper_cases()
    element_cases()
    identities(*result)
    assert not problems
    assert len(passed) == 185
    assert counts["failed_binds"] > 0
    assert counts["native_binds"] == counts["native_success"] + counts["failed_binds"]
