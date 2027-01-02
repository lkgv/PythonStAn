"""Inert declarations lowered to native AST, IR, signatures, evidence and H table."""

from __future__ import annotations

import ast
from dataclasses import replace
from hashlib import sha256
from types import SimpleNamespace

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core.gates import witness_routes_v31 as routes
from pythonstan.tcb_core.gates.indirection_v31 import branch_alias
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import World

BASE = {
    "pkg.core": """
def hidden(x):
    return x + 1
def fallback(x):
    return x
if flag:
    entry=hidden
else:
    entry=fallback
""",
    "pkg.api": """
from .core import entry as run
""",
    "service": """
from pkg.api import run as execute
def invoke(v):
    return execute(v)
""",
}
MAIN = "service.invoke"
A = (MAIN, "pkg.core.hidden")
B = (MAIN, "pkg.core.fallback")
BOTH = {A, B}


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
    scanner = branch_alias.Scanner(w)
    rows = scanner.scan()
    assert {(r.caller, r.target) for r in rows} == expected, (expected, rows, scanner.stats)
    for r in rows:
        assert scanner.scan({r.statement}) == tuple(v for v in rows if v.statement == r.statement)
        assert r.level == "conditional" and routes.reason(w, r) is None and routes.signed_target(r)
        assert set(r.gaps) >= {"module-state", "caller-entry", "import-phase"}
        ops = [p.operation for p in r.path]
        if r.family.endswith(".branch"):
            assert "branch-selection" in r.gaps and "branch-selection" in ops
        assert ops[0] == "function" and ops[-2:] == ["selection-sha256", "bind"]
        assert len(r.path) <= 64
        assert not {"open-bind", "open-arity", "assume-empty"} & set(ops)
    return rows


def query(w, r):
    address = routes.identify(w, "branchalias", r)[0]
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
        assert event.operation.startswith("producer_branchalias.")
        assert event.proof.path[-1].operation == "bind"
    return search


def test_branch_bound_invocations():
    names = []
    w = world(BASE)
    rows = scan(w, BOTH)
    queries = [query(w, r) for r in rows]
    assert len({q.members[2] for q in queries}) == 2
    for row in rows:
        assert row.family == "branchalias.branch"
        assert [p.operation for p in row.path].count("import") == 2
    deliver(w, queries, expect=2)
    deliver(w, queries + queries, expect=2)
    full = world(BASE, shift=True)
    assert rows[0].statement != scan(full, BOTH)[0].statement
    deliver(full, queries, expect=2)
    names.extend(
        ("source", "admit", "deduplicate", "renumber", "full-replay", "nonpropagation", "focused")
    )
    for m, before, after, expected in (
        ("pkg.core", "def hidden(x):", "def hidden(x,y):", {B}),
        ("pkg.core", "def hidden(x):", "@decorator\ndef hidden(x):", {B}),
        ("pkg.core", "entry=hidden", "entry=lambda x:x", {B}),
        ("pkg.core", "entry=hidden", "entry=fallback", {B}),
        ("pkg.core", "entry=hidden", "entry=hidden\n    entry=fallback", {B}),
        ("pkg.core", "entry=hidden", "entry=hidden\n    entry=other", {B}),
        ("pkg.core", "entry=fallback", "entry=fallback\nentry=hidden", {A}),
        ("pkg.core", "entry=fallback", "entry=fallback\nentry=unknown", set()),
        ("pkg.core", "entry=fallback", "entry=fallback\ndel entry", set()),
        (
            "pkg.core",
            "entry=fallback",
            "entry=fallback\ndef change():\n    global entry\n    entry=other",
            set(),
        ),
        ("pkg.core", "entry=fallback", "entry=fallback\nfrom other import *", set()),
        ("pkg.core", "entry=hidden", "def entry(x): return x", {(MAIN, "pkg.core.entry"), B}),
        ("pkg.api", "from .core", "from .absent", set()),
        ("service", "def invoke(v):", "def invoke(v,execute):", set()),
        ("service", "def invoke(v):", "def invoke(v):\n    execute=other", set()),
        ("service", "execute(v)", "execute()", set()),
        ("service", "execute(v)", "execute(other=v)", set()),
        ("service", "execute(v)", "execute(v,x=v)", set()),
        ("service", "execute(v)", "execute(v,v)", set()),
        ("service", "execute(v)", "execute(x=v)", BOTH),
        ("service", "execute(v)", "execute(*v)", set()),
        ("service", "execute(v)", "execute(**v)", set()),
        ("service", "execute(v)", "getattr(pkg,'execute')(v)", set()),
    ):
        try:
            scan(world(edit(m, before, after)), expected)
        except Exception:
            print("failed case", m, before, after, flush=True)
            raise
        names.append((m, before, after))
    simple = "def hidden(x): return x\n"
    alias = simple + "entry=hidden\n"
    for home, service, expected in (
        (alias, "from pkg.core import entry\ndef invoke(x): return entry(x)", "copy"),
        (alias, "import pkg.core as p\ndef invoke(x): return p.entry(x)", "copy"),
        (alias, "import pkg.core\ndef invoke(x): return pkg.core.entry(x)", "copy"),
        (alias, "def invoke(x):\n    from pkg.core import entry\n    return entry(x)", "copy"),
        (alias, "import pkg.core as p\np.entry=other\ndef invoke(x): return p.entry(x)", None),
        (
            alias,
            "import pkg.core as p\ndef invoke(x):\n    p.entry=other\n    return p.entry(x)",
            None,
        ),
        (
            alias,
            "import pkg.core as p\ndef invoke(x):\n    setattr(p, 'entry', other)\n"
            "    return p.entry(x)",
            None,
        ),
        (
            alias,
            "def invoke(x):\n    import pkg.core as p\n    p.entry=other\n    return p.entry(x)",
            None,
        ),
        (
            alias + "globals()['entry']=other\n",
            "from pkg.core import entry\ndef invoke(x): return entry(x)",
            None,
        ),
        (simple, "import pkg.core as p\nrunner=p.hidden\ndef invoke(x): return runner(x)", "copy"),
        (simple, "from pkg.core import hidden\ndef invoke(x): return hidden(x)", None),
        (simple, "from pkg.api import runner\ndef invoke(x): return runner(x)", "export"),
        (alias, "from pkg.core import entry as act\nact=other\ndef invoke(x): return act(x)", None),
        (
            simple + "if test:\n    opt=hidden\nelse:\n    entry=opt\n",
            "from pkg.core import entry\ndef invoke(x): return entry(x)",
            None,
        ),
    ):
        src = {
            "pkg.core": home,
            "pkg.api": "from .core import hidden as runner",
            "service": service,
        }
        try:
            seen = scan(world(src), {A} if expected else set())
        except Exception:
            print("failed import case", home, service, flush=True)
            raise
        if expected:
            assert [r.family for r in seen] == ["branchalias." + expected]
        names.append(("alias", service))
    stale = world(edit("pkg.core", "return x + 1", "return x + 2"))
    scan(stale, BOTH)
    deliver(stale, queries)
    deliver(world(BASE, tainted=("pkg.core",)), queries)
    deliver(w, queries, polluted=("pkg.api",))
    r, q = next((r, q) for r, q in zip(rows, queries, strict=True) if r.target == A[1])
    deliver(w, [replace(q, members=(*q.members[:2], "trace=" + "0" * 64))])
    deliver(w, [replace(q, members=(q.members[0], "target=" + B[1], q.members[2]))])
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
        if step.operation == "alias-write":
            where = var(u.scope_id, op.target)
        elif step.operation == "import":
            where = var(u.scope_id, op.target_var)
        else:
            continue
        deliver(w, [q], known=(where,))
        names.append(("closed-value", step.operation))
    names.extend(nesting())
    assert len(names) == 66


def nesting():
    names = []
    nested = ("service.outer.<locals>.middle.<locals>.inner", A[1])
    nested_src = """from pkg.api import run as execute
def outer():
    def middle():
        def inner(x):
            return execute(x)
        return inner
    return middle
"""
    free = nested_src.replace(
        "from pkg.api import run as execute\ndef outer():",
        "def outer():\n    from pkg.api import run as execute",
    )
    for text in (nested_src, free):
        src = {**BASE, "service": text}
        current = world(src)
        hits = scan(current, {(nested[0], fn) for _, fn in BOTH})
        assert all("closure-instance" in h.gaps for h in hits)
        assert all(sum(p.operation == "lexical-function" for p in h.path) == 2 for h in hits)
        if text == free:
            assert all(any(p.operation == "free-import" for p in h.path) for h in hits)
        requests = [query(current, h) for h in hits]
        deliver(world(src, shift=True), requests, expect=2)
        names.extend(("nested", "capture", "nested-replay"))
    for text in (
        free.replace("        def inner", "        execute=other\n        def inner"),
        free.replace("        def inner", "        @decorate\n        def inner"),
        free.replace("        def inner(x):", "        def inner(x,execute):"),
        free.replace(
            "        def inner(x):",
            "        def inner(x):\n            nonlocal execute\n            execute=other",
        ),
        free.replace("    from pkg.api import run as execute\n", "").replace(
            "    return middle", "    from pkg.api import run as execute\n    return middle"
        ),
    ):
        scan(world({**BASE, "service": text}), set())
        names.append("bad-capture")
    return names
