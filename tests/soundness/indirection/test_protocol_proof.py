"""Adversarial checks for reconstructed interpreter side effects."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_ordered_property_v31 import edges, run
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates.indirection_v31.protocol_proof import Scanner
from pythonstan.tcb_core.gates.indirection_v31.protocol_release import parse
from pythonstan.tcb_core.gates.witness_publication_v31 import current

VALUE = """class Value:
    def __hash__(self): return 17
    def __eq__(self,other): return self.id == other.id
    def __str__(self): return self.label
    def __call__(self,*,flag): return flag
    def __or__(self,other): return self
    def __gt__(self,other): return self.key > other
    def __len__(self): return self.length
"""
SIMPLE = """def use(x):
    return str(x)
"""
MAP = """class Table:
    def __init__(self):
        self.d = {}
    def use(self, key):
        self.d.setdefault(key, 0)
"""
NESTED = """def box():
    seen, scratch = {}, []
    def use(key):
        return key in seen
    return use
"""
LOOP = """def use(xs, ys):
    d={}
    for x in xs:
        pass
    for x in ys:
        d[x]=1
"""


def rows(source, name, *, value=VALUE, prefix=False):
    w = make_world(value + source, "app", prefix=prefix)
    pool = [
        r
        for r in Scanner(w).scan()
        if r.need.owner.qualname.endswith(".use") and r.member.scope.qualname.endswith("." + name)
    ]
    return w, pool


@pytest.mark.parametrize(
    "source,name,action",
    [
        (MAP, "__hash__", "key"),
        (MAP, "__eq__", "collision"),
        (LOOP, "__hash__", "key"),
        (NESTED, "__hash__", "key"),
        (SIMPLE, "__str__", "builtin"),
        (SIMPLE.replace("str(x)", "x | 0"), "__or__", "left"),
        (SIMPLE.replace("str(x)", "0 < x"), "__gt__", "reflected"),
        (SIMPLE.replace("str(x)", "x(flag=True)"), "__call__", "callable"),
        (SIMPLE.replace("str(x)", "not x"), "__len__", "unary"),
        (SIMPLE.replace("str(x)", "x != 0"), "__eq__", "left_negate"),
        (SIMPLE.replace("str(x)", "str(x.field)"), "__str__", "builtin"),
        (SIMPLE.replace("str(x)", "str(x[0])"), "__str__", "builtin"),
        (SIMPLE.replace("str(x)", "str(x.make())"), "__str__", "builtin"),
        (
            "class Table:\n    def use(self):return len(self)\n    def __len__(self):return 3\n",
            "__len__",
            "builtin",
        ),
    ],
)
def test_route(source, name, action):
    w, (row,) = rows(source, name)
    assert row.need.op.role == action
    addr, trail = row.identify(w)
    req = addr.query()
    assert parse(req) == addr
    assert trail[-1][0] == "bind" and tuple(trail[-1][3]) == addr.span
    native = emit(w, req)
    (ev,) = native.events.values()
    assert not ev.exact and ev.receiver.ident is None and ev.proof.anchor is None
    assert ev.proof.request == 0 and ev.target == row.member.scope.scope_id
    for place in row.need.root.uses:
        assert not emit(w, req, known={place}).events
    assert not emit(w, req, closed={ev.site}).events
    assert not emit(w, req, exact={(ev.site, row.member.scope.qualname)}).events
    assert not emit(w, req, req).events
    assert not emit(w, replace(req, scope="app.other")).events
    assert not emit(w, replace(req, subject="1.1.1.1")).events
    assert not emit(w, replace(req, members=(*req.members[:2], "trace=" + "0" * 64))).events
    w2, (other,) = rows(source, name, prefix=True)
    assert other.identify(w2)[0] == addr
    assert len(emit(w2, req).events) == 1
    if row.need.container:
        for place in row.need.container.uses:
            assert not emit(w, req, known={place}).events
        assert any(t[0] == "dictionary" for t in trail)


@pytest.mark.parametrize(
    "source",
    [
        MAP.replace("self.d = {}", "self.d = []"),
        MAP.replace("self.d = {}", "self.d = {}\n        self.d = {}"),
        MAP.replace("self.d.setdefault", "self.other.setdefault"),
        MAP.replace("key, 0", "key, 0, 1"),
        MAP.replace("key, 0", "*key"),
        MAP.replace("key, 0", "0, 0"),
        MAP.replace("setdefault", "clear"),
        NESTED.replace("{}, []", "[], {}"),
        NESTED.replace("key in seen", "key in scratch"),
        NESTED.replace("def use(key):", "def use(key, seen):"),
        LOOP.replace("d[x]=1", "x=1\n        d[x]=1"),
    ],
)
def test_dictionary_nonmatch(source):
    assert not rows(source, "__hash__")[1]
    assert not rows(source, "__eq__")[1]


@pytest.mark.parametrize(
    "code,name",
    [
        ("x(flag=True,extra=1)", "__call__"),
        ("x(True)", "__call__"),
        ("x.other(flag=True)", "__call__"),
        ("x(**x)", "__call__"),
        ("str(1)", "__str__"),
        ("str([])", "__str__"),
        ("str(x, x)", "__str__"),
        ("1 | 2", "__or__"),
        ("x is None", "__eq__"),
    ],
)
def test_malformed(code, name):
    assert not rows(SIMPLE.replace("str(x)", code), name)[1]


def test_fallback_and_shadow():
    assert not rows("def str(x):return 1\n" + SIMPLE, "__str__")[1]
    assert not rows(SIMPLE.replace("use(x)", "use(x,str)"), "__str__")[1]
    assert not rows(
        SIMPLE.replace("str(x)", "not x"),
        "__len__",
        value=VALUE + "    def __bool__(self):return True\n",
    )[1]
    assert not rows(MAP, "__eq__", value=VALUE.replace("__hash__", "vacant"))[1]
    assert not rows(SIMPLE, "__str__", value=VALUE.replace("__str__(self)", "__str__(self,y)"))[1]


@pytest.mark.parametrize("s,name", [(MAP, "__hash__"), (SIMPLE, "__str__")])
def test_terminal(tmp_path, s, name):
    w, (row,) = rows(s, name)
    addr, _ = row.identify(w)
    before = run(tmp_path, VALUE + s)
    after = run(tmp_path, VALUE + s, addr.query())
    assert edges(before, "Exact") == edges(after, "Exact")
    assert repr(before.pt_solver._vals) == repr(after.pt_solver._vals)
    assert all((addr.host, addr.target) in g for g in edges(after, "HeuristicSeed"))
    assert dict(current(after.pt_solver).metrics)["implicit_accepted"] == 1
