"""Only new, synthetic source and statement observations produced by the frontend."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import ir_nodes as ir, orchestrator as core
from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.literal_routes import Scanner, guard
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import World


def world(source, others=None):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        for file, text in {"app.py": source, **(others or {})}.items():
            p = root / file
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text(text)
        metrics = core._Telemetry(
            core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
        )
        s, _, _, left = core._frontend(str(root.resolve()), metrics)
        units = {k: s.sym_index.get_scope_unit(k) for k in s.sym_index.scope_ids_in_project()}
        assert not left
        trees = [
            (u.module_qualname, s.module_trees[i], u.file_path.endswith("/__init__.py"))
            for i, u in units.items()
            if i in s.module_trees and u.kind is ir.ScopeKind.MODULE
        ]
        lens = Lens.from_trees(
            trees,
            {
                u.module_qualname: sha256(Path(u.file_path).read_bytes()).hexdigest()
                for u in units.values()
                if u.kind is ir.ScopeKind.MODULE
            },
        )
        return World(lens, units, s.residual_ports)


CLASSES = """\
class Base:
    def __init__(self, n, caller):
        self.n = n
        self.caller = caller
class First(Base):
    wait = 1
class Second(Base):
    wait = 2
GROUP = [First, Second]
"""
HOST = """\
from pkg import events
class Service:
    def process(self, n):
        for entry in events.GROUP:
            when = entry.wait
            if n != when:
                send(entry(n, self))
"""


def cases(main=HOST, decl=CLASSES, package=""):
    w = world(main, {"pkg/__init__.py": package, "pkg/events.py": decl})
    s = Scanner(w)
    rows = s.scan()
    for row in rows:
        assert (
            row.gaps
            and row.level == "structural"
            and native.reason(w, row) is None
            and native.signed_target(row)
        )
        assert all("$" not in st.symbol for st in row.path)
    assert rows == Scanner(w).scan({row.statement for row in rows})
    return w, rows, s.stats


def test_inherited_distinct_implementations_and_stable_addresses():
    w, rows, stats = cases()
    assert len(rows) == stats["native_binds"] == 2, stats
    assert {r.target for r in rows} == {"pkg.events.Base.__init__"}
    assert len({native.identify(w, "literal", r)[0] for r in rows}) == 2
    assert all(
        set(r.gaps)
        >= {
            "mutable-container",
            "branch",
            "import-state",
            "host-entry",
            "normal-construction",
        }
        for r in rows
    )
    assert all(
        [s.operation for s in r.path][-6:]
        == ["import-module", "read-table", "iter-init", "iter-next", "copy", "bind"]
        for r in rows
    )
    w2, rows2, stats2 = cases(main="\n" + HOST)
    assert stats == stats2
    assert not set(native.identify(w, "literal", r)[0] for r in rows).intersection(
        native.identify(w2, "literal", r)[0] for r in rows2
    )


def test_symbol_import_and_local_sequence():
    for source in [
        HOST.replace("from pkg import events", "from pkg.events import GROUP as registry").replace(
            "events.GROUP", "registry"
        ),
        CLASSES + HOST.partition("\n")[2].replace("events.GROUP", "GROUP"),
    ]:
        _, rows, stats = cases(main=source)
        assert len(rows) == 2, stats


def test_keyword_function_and_wrong_class_arity():
    src = """def hit(*, value): pass
def other(a,b):pass
class Bad:
    def __init__(self):pass
CALLS = (hit,other,Bad)
def run():
    for fn in CALLS:
        fn(value=1)
"""
    _, rows, stats = cases(main=src)
    assert [r.target for r in rows] == ["app.hit"], stats
    assert stats["rejected_arity"] == 2
    assert "mutable-container" not in rows[0].gaps


@pytest.mark.parametrize(
    "call",
    [
        "entry(n)",
        "entry(n,self,caller=self)",
        "entry(*xs)",
        "entry(n,**kwargs)",
        "entry(n,self,extra=True)",
    ],
)
def test_conflicting_or_unknown_calls(call):
    assert not cases(main=HOST.replace("entry(n, self)", call))[1]


@pytest.mark.parametrize(
    "mod",
    [
        "GROUP.clear()",
        "GROUP[0]=First",
        "GROUP=[]",
        "del GROUP",
        "GROUP.append(Second)",
        "alias=GROUP",
        "x=tuple(GROUP)",
        "def reset():\n    global GROUP\n    GROUP=[First]",
    ],
)
def test_provider_mutation_or_escapes(mod):
    assert not cases(decl=CLASSES + mod + "\n")[1]


@pytest.mark.parametrize(
    "mod",
    [
        "events.GROUP.clear()",
        "events.GROUP[0]=None",
        "events.GROUP=[]",
        "events=None",
        "alias=events.GROUP",
        "setattr(events,'GROUP',())",
        "setattr(events,unknown,())",
        "del events.GROUP",
    ],
)
def test_consumer_mutation_or_escapes(mod):
    assert not cases(main=HOST + mod + "\n")[1]


@pytest.mark.parametrize(
    "decl",
    [
        CLASSES.replace("class Base:", "class Base:\n    def __new__(cls,*args):return None"),
        CLASSES.replace("class Base:", "@decorate\nclass Base:"),
        CLASSES.replace("class Base:", "class Base(metaclass=Meta):"),
        CLASSES.replace("class Base:", "class Base(External):"),
        CLASSES.replace("    def __init__", "    @staticmethod\n    def __init__"),
        CLASSES.replace("class Base:", "class Base:pass\nclass Base:"),
        CLASSES.replace("GROUP =", "GROUP = other ="),
        CLASSES.replace("GROUP =", "if False:\n    GROUP ="),
        CLASSES.replace("[First, Second]", "[make()]"),
    ],
)
def test_ambiguous_custom_or_transformed_decl(decl):
    assert not cases(decl=decl)[1]


@pytest.mark.parametrize(
    "main",
    [
        HOST.replace("process(self, n)", "process(self,n,events)"),
        HOST.replace("if n != when:", "if False:"),
        HOST.replace("when = entry.wait", "entry = replacement"),
        HOST.replace("send(entry(n, self))", "return\n                send(entry(n, self))"),
        HOST.replace("if n != when:", "def inner():"),
        HOST.replace("send(entry(n, self))", "return 1") + "        entry(n, self)\n",
    ],
)
def test_shadow_dead_or_reassigned(main):
    assert not cases(main=main)[1]


def test_package_shadow():
    assert not cases(package="events = None\n")[1]


def make_engine(w):
    ev = SimpleNamespace(known=set(), blocked=set(), closed=set(), polluted=set(), exact=set())
    return SimpleNamespace(world=w, ev=ev, table=SimpleNamespace(events={}))


def test_guard_and_one_way_publication():
    w, rows, _ = cases()
    engine = make_engine(w)
    for n, row in enumerate(rows):
        guard(engine, row)
        assert native._admit(engine, n, row) == ("accepted" if n == 0 else "covered")
    assert len(engine.table.events) == 1 and not engine.ev.exact
    event = next(iter(engine.table.events.values()))
    assert not event.exact and event.proof.anchor is None and event.receiver.ident is None


def test_guard_revokes_every_carrier_with_closed_or_blocked_value():
    w, rows, _ = cases()
    row = rows[0]
    for step in row.path:
        if step.operation in {"read-table", "iter-init", "iter-next", "copy"}:
            u, op = w.layout[step.site]
            for name in ("known", "blocked"):
                engine = make_engine(w)
                getattr(engine.ev, name).add(var(u.scope_id, op.target))
                with pytest.raises(Refused):
                    guard(engine, row)
                assert not engine.table.events
    engine = make_engine(w)
    engine.ev.closed.add(row.statement)
    with pytest.raises(Refused):
        guard(engine, row)
    engine = make_engine(w)
    engine.ev.polluted.add("pkg.events")
    with pytest.raises(Refused):
        guard(engine, row)
    assert not engine.table.events


def test_guard_stale_label_and_site():
    w, rows, _ = cases()
    row = rows[0]
    engine = make_engine(w)
    for index, step in enumerate(row.path):
        if step.operation in {
            "layout",
            "literal-sequence",
            "initializer",
            "read-table",
            "iter-init",
            "iter-next",
            "copy",
            "bind",
        }:
            path = list(row.path)
            path[index] = step._replace(symbol="unrelated")
            with pytest.raises(Refused):
                guard(engine, row._replace(path=tuple(path)))
    with pytest.raises(Refused):
        guard(engine, row._replace(statement=-1))
    assert not engine.table.events


def test_guard_preserves_an_ordinary_function_entry():
    w, rows, _ = cases(
        main="def cb(x):pass\nITEMS=[cb]\ndef run():\n    for fn in ITEMS:\n        fn(2)\n"
    )
    assert len(rows) == 1
    guard(make_engine(w), rows[0])
