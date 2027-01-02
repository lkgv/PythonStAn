"""Inert declarations lowered to native AST, IR, signatures, evidence and H table."""

from __future__ import annotations

import ast
import re
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

import pytest

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core.gates import witness_routes_v31 as routes
from pythonstan.tcb_core.gates.indirection_v31 import class_table
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_search_v31 import Search, first
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import World

BASE = {
    "specs": """
class Base:
    def __init__(self, ctx, settings): pass
    def parse(self, data): return self.read(data)
class Word(Base):
    def read(self,data): return data
class Flag(Base):
    def read(self,data): return data
choices={'a': Word,'b': Flag}
""",
    "logic": """
class Record:
    def __init__(self,ctx,kind=None,settings=None):
        if kind is None:
            kind=ctx.options['a']
        self.value=kind(ctx,settings)
    def display(self,x):
        return self.value.parse(x)

def assemble(ctx,k):
    selected=ctx.options[k]
    return Record(ctx=ctx,kind=selected)
class Dispatch:
    def __init__(self, env, k):
        self.record=assemble(env,k)
""",
    "service": """
class Service:
    def __init__(self):
        from specs import choices
        self.options=choices.copy()
    def make(self,key):
        from logic import Dispatch
        return Dispatch(self,key)

def run(key):
    env=Service()
    return env.make(key)
""",
}
C = {("logic.Record.__init__", "specs.Base.__init__")}
P = C | {("logic.Record.display", "specs.Base.parse")}
W = ("specs.Base.parse", "specs.Word.read")
F = ("specs.Base.parse", "specs.Flag.read")
ALL = P | {W, F}


def world(src, *, tainted=(), shift=False):
    builder = IRAndCFGBuilder(typed_context_protocol=True)
    units = {}
    trees = []
    hashes = {}
    data = {"tests.unrelated": "def other():return 0\n"} if shift else {}
    data.update(src)
    for m, text in data.items():
        p = f"<{m}>"
        tree = ast.parse(text, p)
        tac = TACLoweringPass(p).lower_module(tree)
        scopes, _ = builder.build_module(p, m, text, tac)
        units.update((u.scope_id, u) for u in scopes)
        hashes[m] = sha256(text.encode()).hexdigest()
        trees.append((m, tree, False))
    return World(Lens.from_trees(trees, hashes), units, frozenset(tainted))


def edit(m, a, b):
    assert a in BASE[m], (m, a)
    return {**BASE, m: BASE[m].replace(a, b)}


def scan(w, expected):
    scanner = class_table.Scanner(w)
    rows = scanner.scan()
    assert {(r.caller, r.target) for r in rows} == expected, (expected, rows, scanner.stats)
    for r in rows:
        assert scanner.scan({r.statement}) == tuple(v for v in rows if v.statement == r.statement)
        assert r.level == "conditional" and routes.reason(w, r) is None and routes.signed_target(r)
        assert set(r.gaps) >= {
            "nominal-owner",
            "owner-entry",
            "holder-instance",
            "dictionary-state",
        }
        ops = [p.operation for p in r.path]
        assert "nominal-owner" in ops and "selected-class" in ops and "copy-table" in ops
        assert ops.index("owner-read") < ops.index("selected-class")
        assert ops[-2:] == ["source-sha256", "bind"]
        assert len(r.path) <= 64
        assert not {"open-bind", "open-arity", "assume-empty"} & set(ops)
    return rows


def query(w, r):
    address = routes.identify(w, "classtable", r)[0]
    assert routes.Direction.request(address.query()) == address
    return address.query()


def deliver(w, requests, *, known=(), closed=(), exact=(), polluted=(), expect=0):
    evidence = Evidence(
        {},
        {},
        frozenset(known),
        frozenset(),
        frozenset(closed),
        frozenset(),
        frozenset(exact),
        frozenset(polluted),
    )
    search = Search(w, evidence)
    routes.release(search, SimpleNamespace(queries=tuple(requests)))
    assert len(search.table.events) == expect, (expect, dict(search.table.count))
    assert not search.table.pending and not search.table.values and not search.table.links
    for event in search.table.events.values():
        assert not event.exact and event.receiver.ident is None
        assert event.proof.anchor is None and event.proof.allocation is None
        assert (
            requests[event.proof.request].members[1] == "target=" + w.units[event.target].qualname
        )
        assert event.operation.startswith("producer_classtable.")
        assert event.proof.path[-1].operation == "bind"
    return search


def test_class_table_and_live_refusals():
    names = []
    w = world(BASE)
    rows = scan(w, ALL)
    requests = [query(w, r) for r in rows]
    deliver(w, requests, expect=len(rows))
    full = world(BASE, shift=True)
    assert sorted((r.caller, r.target, r.statement) for r in rows) != sorted(
        (r.caller, r.target, r.statement) for r in scan(full, ALL)
    )
    deliver(full, requests, expect=len(rows))
    names.extend(("source", "admit", "renumber", "full-replay", "nonpropagation", "focused"))
    for m, before, after, expected in (
        ("service", "env=Service()", "env=unknown", set()),
        ("service", "Dispatch(self,key)", "Dispatch(other,key)", set()),
        ("service", "Dispatch(self,key)", "Dispatch(self)", set()),
        ("service", "Dispatch(self,key)", "Dispatch(self,*key)", set()),
        ("service", "Dispatch(self,key)", "Dispatch(self,key,**kw)", set()),
        ("service", "choices.copy()", "choices", set()),
        ("service", "choices.copy()", "choices.copy(unexpected)", set()),
        (
            "service",
            "self.options=choices.copy()",
            "self.options=choices.copy()\n        self.options.clear()",
            set(),
        ),
        (
            "service",
            "self.options=choices.copy()",
            "self.options=choices.copy()\n        self.options=other",
            set(),
        ),
        ("service", "class Service:", "@replace\nclass Service:", set()),
        ("logic", "assemble(env,k)", "assemble(other,k)", set()),
        ("logic", "assemble(env,k)", "assemble(env,k,ctx=env)", set()),
        ("logic", "selected=ctx.options[k]", "ctx=other\n    selected=ctx.options[k]", set()),
        ("logic", "selected=ctx.options[k]", "selected=ctx.options['x']", set()),
        ("logic", "selected=ctx.options[k]", "selected=ctx.options['a']", P | {W}),
        (
            "logic",
            "selected=ctx.options[k]",
            "ctx.options.clear()\n    selected=ctx.options[k]",
            set(),
        ),
        ("logic", "ctx.options[k]", "other.options[k]", set()),
        ("logic", "kind=selected", "kind=other", set()),
        ("logic", "ctx=ctx,kind", "ctx=other,kind", set()),
        ("logic", "kind is None", "kind is not None", set()),
        ("logic", "kind(ctx,settings)", "kind(ctx)", set()),
        ("logic", "kind(ctx,settings)", "kind(ctx,*settings)", set()),
        ("logic", "kind(ctx,settings)", "kind(other,settings)", set()),
        ("logic", "kind(ctx,settings)", "kind(ctx,settings)\n        self.value=other", set()),
        ("logic", "return self.value.parse(x)", "return other.value.parse(x)", C),
        ("logic", "return self.value.parse(x)", "return self.value.parse()", C),
        ("logic", "return self.value.parse(x)", "return self.value.parse(x,**kw)", C),
        ("specs", "return self.read(data)", "return self.read()", P),
        ("specs", "return self.read(data)", "return other.read(data)", P),
        ("specs", "'a': Word", "'b': Word", set()),
        ("specs", "'a': Word", "key: Word", set()),
        ("specs", "'a': Word", "'a': unresolved", set()),
        ("specs", "class Word(Base):", "@replace\nclass Word(Base):", set()),
        ("specs", "class Flag(Base):", "class Flag(Base, metaclass=Meta):", set()),
        ("specs", "choices={", "Word.read=other\nchoices={", set()),
        (
            "specs",
            "choices={'a': Word,'b': Flag}",
            "choices={'a': Word,'b': Flag}\nchoices['a']=Flag",
            set(),
        ),
    ):
        try:
            scan(world(edit(m, before, after)), expected)
        except Exception:
            print("failed case", m, before, after, flush=True)
            raise
        names.append((m, before, after))
    stale = world(edit("specs", "'a': Word", "'z': Word"))
    scan(stale, ALL)
    deliver(stale, requests)
    deliver(world(BASE, tainted=("specs",)), requests)
    deliver(w, requests, polluted=("logic",))
    target = next(
        (r, q) for r, q in zip(rows, requests, strict=True) if r.target == "specs.Word.read"
    )
    r, q = target
    bad = replace(q, members=(*q.members[:2], "trace=" + "0" * 64))
    deliver(w, [bad])
    deliver(w, [replace(q, members=(q.members[0], "target=specs.Flag.read", q.members[2]))])
    deliver(w, [q], closed=(r.statement,))
    deliver(w, [q], exact=((r.statement, r.target),))
    host, call = w.layout[r.statement]
    deliver(w, [q], known=(var(host.scope_id, call.func_var),))
    names.extend(
        (
            "stale-same-span",
            "tainted",
            "polluted",
            "forged",
            "target-substitution",
            "closed",
            "covered",
            "closed-operand",
        )
    )
    for step in r.path:
        u, op = w.layout[step.site]
        if step.operation == "nominal-owner":
            fn = w.units[op.child_scope_id]
            where = var(fn.scope_id, first(fn))
        elif step.operation in (
            "owner-read",
            "product-read",
            "product-member",
            "same-receiver",
        ) or step.operation in ("store-table", "store-product"):
            where = var(u.scope_id, op.base_var)
        elif step.operation == "select":
            deliver(w, [q], known=(var(u.scope_id, op.index_var),))
            names.append("known-index")
            where = var(u.scope_id, op.target)
        elif step.operation == "apply-class":
            deliver(w, [q], closed=(step.site,))
            where = var(u.scope_id, op.func_var)
        elif step.operation in ("argument", "selected-class"):
            label = next(p.symbol for p in r.path if p.site == step.site and p.operation == "bind")
            where = var(w.keys[label][0].scope_id, step.symbol)
        else:
            continue
        deliver(w, [q], known=(where,))
        names.append(("closed-value", step.operation))
    product = next(p for p in r.path if p.operation == "bind" and p.symbol == "specs.Base.parse")
    deliver(w, [q], closed=(product.site,))
    names.append("closed-intermediate")
    assert len(names) == 65


def test_rebuild_rejects_stale_or_incompatible_routes():
    # A body edit retaining names and spans invalidates old requests even when the pair survives.
    w = world(BASE)
    req = [query(w, r) for r in scan(w, ALL)]
    changed = world(edit("specs", "return data", "return None"))
    scan(changed, ALL)
    deliver(changed, req)
    wrong = world(edit("logic", "ctx=ctx,kind=selected", "ctx=ctx,kind=selected,**extra"))
    scan(wrong, set())
    handlers = world(edit("logic", "def display(self,x):", "@property\n    def display(self,x):"))
    scan(handlers, C)
    empty = world(
        edit(
            "specs",
            "def read(self,data): return data",
            "def read(self,data): return data\n    def __new__(cls): return None",
        )
    )
    scan(empty, set())
    success = deliver(w, req, expect=len(req))
    probed = dict(success.table.count)
    assert probed["producer_classtable_native_binds"] > 0
    assert probed["producer_classtable_tables"] == 1
    assert probed["producer_classtable_entries"] == 2
    assert probed["producer_classtable_bridges"] == 1
    assert probed["producer_accepted"] == len(req)


def rename(s):
    names = {
        "Service": "Manifest",
        "Dispatch": "Tree",
        "Record": "Page",
        "Base": "Slot",
        "Word": "One",
        "Flag": "Two",
        "make": "build",
        "display": "format",
        "assemble": "materialize",
        "parse": "encode",
        "read": "visit",
        "choices": "converters",
        "options": "transforms",
        "env": "origin",
        "ctx": "registry",
        "kind": "factory",
        "value": "implementation",
        "k": "selector",
        "settings": "extras",
        "selected": "chosen",
        "logic": "logic",
        "service": "service",
        "specs": "specs",
    }
    return re.sub(r"\b\w+\b", lambda hit: names.get(hit[0], hit[0]), s)


def check(src, expected):
    w = world(src)
    rows = scan(w, expected)
    requests = [query(w, r) for r in rows]
    deliver(w, requests, expect=len(rows))
    return requests


def variations():
    programs = {}
    programs["renamed"] = (
        {k: rename(v) for k, v in BASE.items()},
        {(rename(h), rename(t)) for h, t in ALL},
    )
    x = edit("service", "import Dispatch", "import Dispatch as Router")
    x["service"] = x["service"].replace("Dispatch(self,key)", "Router(self,key)")
    programs["aliased-ctor"] = (x, ALL)
    x = edit("service", "import choices", "import choices as bank")
    x["service"] = x["service"].replace("choices.copy()", "bank.copy()")
    programs["aliased-table"] = (x, ALL)
    x = edit("logic", "def assemble(ctx,k):", "def assemble(*,ctx,k):")
    x["logic"] = x["logic"].replace("assemble(env,k)", "assemble(k=k,ctx=env)")
    programs["kw-only-ordered"] = (x, ALL)
    x = edit("logic", "def assemble(ctx,k):", "def assemble(ctx,/,k):")
    x["logic"] = x["logic"].replace("assemble(env,k)", "assemble(ctx=env,k=k)")
    programs["pos-only-by-name"] = (x, set())
    x = edit("logic", "def assemble(ctx,k):", "def assemble(ctx,/,k):")
    programs["pos-only"] = (x, ALL)
    x = edit("logic", "ctx.options[k]", "ctx.options['b']")
    programs["literal"] = (x, P | {F})
    x = edit("logic", "selected=ctx.options[k]", "selected=ctx.options[k]\n    selected=unknown")
    programs["selected-reassigned"] = (x, set())
    x = BASE.copy()
    x["service"] = x["service"].replace("Dispatch(self,key)", "Dispatch(self,key,env=self)")
    programs["double-bind"] = (x, set())
    x = edit("logic", "def display(self,x):", "def display(self,x):\n        self=other")
    programs["holder-reassigned"] = (x, C)
    return programs


@pytest.mark.parametrize(
    ("program", "expected"), list(variations().values()), ids=list(variations())
)
def test_class_table_variations(program, expected):
    check(program, expected)
