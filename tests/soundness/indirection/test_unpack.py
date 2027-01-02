"""Exercise finite pack reconstruction against source and actual solver state."""

from dataclasses import replace

import pytest
from tests.soundness.indirection.test_variadic_use import emit
from tests.soundness.test_ordered_property_v31 import edges, run
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.unpack_call import Scanner
from pythonstan.tcb_core.gates.witness_table_v31 import var

BASE = """class Handler:
    def take(self, k, *, disc=False):
        return k
"""
COPY = (
    BASE
    + """
def route(out, k, **opts):
    old = opts.copy()
    opts = old.copy()
    out.take(k, **opts)
"""
)
LOOP = (
    BASE
    + """
def route(items, **opts):
    for key, out in items:
        yield key, out.take(key, **opts)
"""
)
CLOSURE = (
    BASE
    + """
def wrapper(**kw):
    def route(out, k):
        return out.take(k, **kw)
    return route
"""
)
MODULE = """if F:
    KEYS = {'a','b'}
else:
    KEYS = {'z'}
class Handler:
    def take(self,*ks): return ks
def route(out):
    return out.take(*KEYS)
"""
HELPER = """class Handler:
    def pack(self,k): return k,k
    def take(self, left, right): return left
    def route(self,k):
        return self.take(*self.pack(k))
"""
LITERAL = (
    BASE
    + """
def route(out,k):
    return out.take(*(k,))
"""
)


def data(s, prefix=False):
    w = make_world(s, "app", prefix=prefix)
    return w, [x for x in Scanner(w).scan() if x.target.endswith(".take")]


def question(s):
    w, (r,) = data(s)
    d, _ = native.identify(w, "unpack", r)
    assert native.reason(w, r) is None and native.signed_target(r)
    return w, r, d.query()


@pytest.mark.parametrize("s", [COPY, LOOP, CLOSURE, MODULE, HELPER, LITERAL])
def test_terminal(s):
    w, r, q = question(s)
    t = emit(w, q)
    assert len(t.events) == 1 and not t.values
    row = next(iter(t.events.values()))
    assert not row.exact and row.proof.anchor is None and row.receiver.ident is None
    w2, _ = data(s, True)
    assert len(emit(w2, q).events) == 1
    assert not emit(w, q, closed={r.statement}).events
    assert not emit(w, q, exact={(r.statement, r.target)}).events
    u, op = w.layout[r.statement]
    base = w.single(u, op.func_var)
    for slot in (op.func_var, base.base_var):
        assert not emit(w, q, known={var(u.scope_id, slot)}).events
    assert not emit(w, replace(q, members=(*q.members[:2], "trace=" + "f" * 64))).events


@pytest.mark.parametrize(
    "s",
    [
        COPY.replace("old = opts.copy()", "old = other.copy()"),
        COPY.replace("old = opts.copy()", "old = opts"),
        COPY.replace("old = opts.copy()", "opts.update(other)\n    old = opts.copy()"),
        COPY.replace("old = opts.copy()", "publish(opts)\n    old = opts.copy()"),
        COPY.replace("old = opts.copy()", 'opts["other"] = k\n    old = opts.copy()'),
        COPY.replace("opts = old.copy()", "opts = old.copy(2)"),
        COPY.replace("opts = old.copy()", "opts = old.copy()\n    del opts"),
        COPY.replace("opts = old.copy()", "opts = old.copy()\n    opts = junk"),
        COPY.replace("opts = old.copy()", 'opts = old.copy()\n    if opts: opts["k"]=k'),
        COPY.replace("out.take(k,", "out.take(opts.clear(),"),
        COPY.replace("out.take(k,", "out.take("),
        COPY.replace("out.take(k, **opts)", "out.take(k, **opts, **opts)"),
        COPY.replace("out.take(k, **opts)", "out.take(k, **opts, k=k)"),
        COPY.replace("out.take(k, **opts)", "out.take(*args, **opts)"),
        COPY.replace("**opts):", "opts):"),
        COPY.replace("def take", "@custom\n    def take"),
        COPY.replace("disc=False", "disc"),
        COPY.replace("out.take", "unknown.take"),
        CLOSURE.replace("    return route", "    kw.clear()\n    return route"),
        CLOSURE.replace(
            "    return route",
            "    def edit():\n        nonlocal kw\n        kw = {}\n    return route",
        ),
        LOOP.replace("yield key,", "out=other\n        yield key,"),
        LOOP.replace("key, out in", "out, out in"),
        MODULE.replace("self,*ks", "self,k"),
        MODULE.replace("route(out)", "route(out, KEYS)"),
        MODULE.replace("{'a','b'}", "f()"),
        MODULE.replace("class Handler", "KEYS.add(0)\nclass Handler"),
        MODULE.replace("{'a','b'}", "[x for x in other]"),
        LITERAL.replace("*(k,)", "*(k,k)"),
        LITERAL.replace("*(k,)", "*(*xs,)"),
        HELPER.replace("return k,k", "return k,"),
        HELPER.replace("return k,k", "yield k,k"),
        HELPER.replace("return k,k", "return other"),
        HELPER.replace("return k,k", "return (*data,k)"),
        HELPER.replace("pack(self,k)", "pack(self,k,extra)"),
        HELPER.replace("self.pack(k)", "other.pack(k)"),
        HELPER.replace("self.pack(k)", "self.pack(**k)"),
        HELPER.replace("def pack", "async def pack"),
        HELPER.replace("def pack", "@cache\n    def pack"),
        HELPER.replace("self.take", "super().take"),
    ],
)
def test_unbacked(s):
    _, rows = data(s)
    assert not rows


def test_new_edge_quarantined(tmp_path):
    _, _, q = question(COPY)
    prior = run(tmp_path, COPY)
    after = run(tmp_path, COPY, q)
    pair = ("app.route", "app.Handler.take")
    assert all(pair not in a for a in edges(prior, "HeuristicSeed"))
    assert all(pair in a for a in edges(after, "HeuristicSeed"))
    assert edges(prior, "Exact") == edges(after, "Exact")
    assert repr(prior.pt_solver._vals) == repr(after.pt_solver._vals)
