"""Native proof checks on temporary synthetic packages only."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import (
    witness_publication_v31 as pub,
    witness_registry_v31 as registry,
)
from pythonstan.tcb_core.gates.witness_table_v31 import Table
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import AdaptiveBitSet, ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

CORE = """
_handlers = set()

def register(fn):
    _handlers.add(fn)
    return fn

def dispatch(value):
    left = set(_handlers)
    for action in left:
        action(value)
"""

APP = """
from core import register, dispatch

@register
def first(value):
    return value

@register
def second(value):
    return value

def enable():
    def nested(value):
        return value
    register(nested)

enable()
dispatch(5)
"""


@contextmanager
def add_registry(log, enabled=True):
    original = pub.registry.supplement

    def hook(ctx, result):
        s = ctx.s
        before = (
            s.settled_publication(),
            s._intern.slot_count(),
            s._intern.atom_count(),
            frozenset(s._vals.items()),
        )
        if enabled:
            original(ctx, result)
        after = (
            s.settled_publication(),
            s._intern.slot_count(),
            s._intern.atom_count(),
            frozenset(s._vals.items()),
        )
        assert before == after, "gate modified solver"
        log.update(ctx=ctx, table=result)

    with patch.object(pub.registry, "supplement", hook):
        yield


def run(core=CORE, app=APP, *, enabled=True, other=None, library=False):
    with TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "core.py").write_text(core)
        (root / "app.py").write_text(app)
        if isinstance(other, dict):
            for module, text in other.items():
                assert module.isidentifier() and module not in ("core", "app")
                (root / (module + ".py")).write_text(text)
        elif other:
            (root / "extra.py").write_text(other)
        log = {}
        plan = FixpointPlan(positive_events=True, independent_stages=True, decorated_seeds=True)
        opts = PointerAnalysisOptions(
            fixpoint=plan, separate_decorator_returns=True, external_library_callers=library
        )
        with add_registry(log, enabled):
            out = DemandDrivenOrchestrator().run_project(
                str(root),
                enable_local_refine=False,
                enable_smt=False,
                enable_backfill=False,
                max_refinement_queries=0,
                pointer_opts=opts,
            )
        s = out.pt_solver
        records = pub.current(s)
        assert records is not None and records.revision is s.settled_publication()
        edges = {
            (q.caller_scope, q.callee_qualname, q.callsite_line, q.provenance)
            for q in CallGraphClient().extract_call_graph(out, current=True)
        }
        added = [ev for ev in records.proof if ev.operation == "registry"]
        log.update(out=out, claims=added, edges=edges)
        return log


def raw(log):
    s = log["out"].pt_solver
    return {
        (e.caller_scope, e.callee_qualname, e.callsite_line, e.provenance)
        for i, e in s.call_edges_by_statement()
    }


def claims(log):
    return {log["table"].world.units[e.target].qualname for e in log["claims"]}


def invoke(log):
    view = Table(log["table"].world, log["table"].ev)
    registry.supplement(log["ctx"], view)
    return view


def names(view):
    return {view.world.units[e.target].qualname for e in view.events.values()}


GOOD = {"app.first", "app.second", "app.enable.<locals>.nested"}


class NativeTests(unittest.TestCase):
    def test_two_exports(self):
        off = run(enabled=False)
        on = run()
        self.assertEqual(claims(off), set())
        self.assertEqual(claims(on), GOOD)
        self.assertEqual(
            on["edges"] - off["edges"],
            {("core.dispatch", n.replace(".", ":", 1), 11, "Exact") for n in GOOD},
        )
        self.assertEqual(raw(on) - raw(off), {("core.dispatch", n, 11, "Exact") for n in GOOD})
        self.assertFalse(off["edges"] - on["edges"])
        self.assertFalse(raw(off) - raw(on))
        self.assertEqual(on["out"].pt_solver._vals, off["out"].pt_solver._vals)
        for e in on["claims"]:
            self.assertTrue(e.exact)
            self.assertIsNone(e.proof.request)
            self.assertEqual(e.receiver.form, "function")
            self.assertEqual(
                [p.operation for p in e.proof.path],
                ["function", "register", "registry", "insert", "snapshot", "iterate", "invoke"],
            )

    def test_binder(self):
        for sig in ["def first(x,y):", "def first(*,x):", "def first(x,*,missing):"]:
            with self.subTest(sig=sig):
                log = run(app=APP.replace("def first(value):", sig))
                self.assertEqual(claims(log), GOOD - {"app.first"})
        log = run(app=APP.replace("def first(value):", "def first(value, /, optional=None):"))
        self.assertEqual(claims(log), GOOD)
        log = run(core=CORE.replace("action(value)", "action(*value)"))
        self.assertEqual(claims(log), set())

    def test_variants(self):
        for ctor, write, copy in [
            ("list", "append", "list"),
            ("list", "append", "tuple"),
            ("set", "add", "tuple"),
        ]:
            core = (
                CORE.replace("set()", ctor + "()")
                .replace("add(fn)", write + "(fn)")
                .replace("set(_handlers)", copy + "(_handlers)")
            )
            with self.subTest(ctor=ctor, write=write, copy=copy):
                self.assertEqual(claims(run(core=core)), GOOD)
        direct = CORE.replace(
            "left = set(_handlers)\n    for action in left:", "for action in set(_handlers):"
        )
        self.assertEqual(claims(run(core=direct)), GOOD)

    def test_interference(self):
        branches = {
            "local primitive": "set = lambda value=(): value\n" + CORE,
            "nested primitive": CORE.replace("left = set", "set = lambda x: x\n    left = set"),
            "alias reads": CORE + "\nescaped = _handlers\n",
            "root replaced": CORE + "\n_handlers = set()\n",
            "global deletion": CORE + "\ndel _handlers\n",
            "clear": CORE + "\n_handlers.clear()\n",
            "write guarded": CORE.replace("_handlers.add(fn)", "if False: _handlers.add(fn)"),
            "no insert": CORE.replace("_handlers.add(fn)", "pass"),
            "other value": CORE.replace("_handlers.add(fn)", "_handlers.add(dispatch)"),
            "cross collection": CORE + "\n_other = set()\n",
            "sink rebinding": CORE.replace(
                "action(value)", "action = print\n        action(value)"
            ),
            "no active sink": CORE.replace("def dispatch(value):", "def uncalled(value):")
            + "\ndef dispatch(value): pass\n",
            "copied elsewhere": CORE.replace("set(_handlers)", "set({_handlers})"),
            "wrong initializer": CORE.replace("set()", "dict()"),
        }
        branches["cross collection"] = branches["cross collection"].replace(
            "set(_handlers)", "set(_other)"
        )
        for title, core in branches.items():
            with self.subTest(title=title):
                self.assertFalse(run(core=core)["claims"])

    def test_cross_module(self):
        for other in [
            "from core import _handlers",
            "import core\ncore._handlers = set()",
            "import core\ncore._handlers.clear()",
            "import builtins\nbuiltins.set = lambda x: x",
        ]:
            with self.subTest(other=other):
                self.assertFalse(run(other=other)["claims"])

    def test_route_selectivity(self):
        log = run()
        s = log["out"].pt_solver
        frames = s._frames
        registrar = next(k for k, x in s._scopes.items() if x.qualname == "core.register")
        self.assertTrue(registrar in frames.clean and registrar in frames.active)
        ev = next(e for e in log["claims"] if e.receiver.cls == "app.first")
        site = ev.proof.path[1].site
        self.assertIn((registrar, site, 0), frames.routes)
        self.assertNotIn((registrar, site, 1), frames.routes)
        frames.routes.add((registrar, site, 1))
        self.assertEqual(names(invoke(log)), GOOD - {"app.first"})
        frames.routes.remove((registrar, site, 0))
        self.assertEqual(names(invoke(log)), GOOD - {"app.first"})
        frames.routes.remove((registrar, site, 1))
        self.assertEqual(names(invoke(log)), GOOD - {"app.first"})
        frames.routes.add((registrar, site, 0))
        self.assertEqual(names(invoke(log)), GOOD)
        frames.clean.remove(registrar)
        self.assertFalse(names(invoke(log)))

    def test_no_public_join(self):
        log = run()
        s = log["out"].pt_solver
        frames = s._frames
        uid = next(k for k, x in s._scopes.items() if x.qualname == "core.register")
        frm = log["out"].intern._slot_map[ids.SlotDescriptor(ids.SlotKind.PARAM, uid, "fn")]
        clean = s._slot(frm)
        clone = frames.mapping[frm]
        before = s._slot(clone)
        self.assertNotEqual(frm, clone)
        marker = next(iter(clean.v_exact))
        hint = Value(v_heur=AdaptiveBitSet.singleton(marker))
        s._vals[clone] = before.join(hint, s._norm)
        self.assertTrue(s.get_slot_val(frm).v_heur)
        self.assertEqual(names(invoke(log)), GOOD)
        s._vals[frm] = clean.join(hint, s._norm)
        self.assertFalse(names(invoke(log)))
        # A genuine callable only on the speculative clone cannot be promoted.
        s._vals[clone] = clean
        s._vals[frm] = Value.bottom()
        self.assertFalse(names(invoke(log)))

    def test_quarantine_and_residual(self):
        log = run()
        s = log["out"].pt_solver
        f = s._frames
        ev = log["claims"][0]
        f.clean.add(ev.host)
        f.active.add(ev.host)
        self.assertFalse(names(invoke(log)))
        f.active.discard(ev.host)
        self.assertEqual(names(invoke(log)), GOOD)
        log["table"].ev = replace(log["table"].ev, closed={ev.site})
        self.assertFalse(names(invoke(log)))
        log["table"].ev = replace(log["table"].ev, closed=set(), polluted={"core"})
        self.assertFalse(names(invoke(log)))

    def test_native_revision_retraction(self):
        log = run()
        s = log["out"].pt_solver
        self.assertEqual(sum(e[0] == "core.dispatch" for e in raw(log)), 3)
        active = pub.current(s)
        self.assertIsNotNone(active)
        ev = log["claims"][0]
        cert = s._intern.alloc_cert_id()
        s.add_base_fact(ev.proof.anchor, Value.from_exact_atom(ids.NONE_ATOM_ID), cert)
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(e[0] == "core.dispatch" for e in raw(log)))
        s.solve_to_fixpoint()
        self.assertIsNotNone(s.settled_publication())
        self.assertIsNot(s.settled_publication(), active.revision)
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(e[0] == "core.dispatch" for e in raw(log)))
        s.invalidate_certificate(cert)
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(e[0] == "core.dispatch" for e in raw(log)))


RESTORE = """
import core
from contextlib import contextmanager
from bridge import Marker

@contextmanager
def save_then_use():
    old = set(core._handlers)
    try:
        yield
    finally:
        core._handlers = old
"""

BRIDGE = """
import app
class Marker:
    pass
"""

WRITES = """
from types import SimpleNamespace
class Holder:
    pass

def fixture():
    x = Holder()
    x.link = SimpleNamespace()
    x.link.set = SimpleNamespace()
"""


class TestGuards(unittest.TestCase):
    def test_order(self):
        early = APP.replace("dispatch(5)", "").replace(
            "@register\ndef first", "dispatch(5)\n@register\ndef first"
        )
        self.assertFalse(claims(run(app=early)))
        dead = APP.replace("dispatch(5)", "if False: dispatch(5)")
        self.assertFalse(claims(run(app=dead)))
        drop = APP.replace("register(nested)", "if False: register(nested)")
        self.assertEqual(claims(run(app=drop)), GOOD - {"app.enable.<locals>.nested"})

    def test_primitives(self):
        cases = [
            'import builtins as b\nsetattr(b,"set",lambda x:x)',
            'import builtins as b\nb.__dict__["set"] = lambda x:x',
            'import core\ngetattr(core,"_handlers").clear()',
            "import builtins\ndel builtins.set",
            "import builtins\nbuiltins.set = set",
        ]
        for other in cases:
            with self.subTest(other=other):
                self.assertFalse(claims(run(other=other)))
        self.assertFalse(
            claims(run(core=CORE + "\ndef alter():\n    global set\n    set = lambda x:x\nalter()"))
        )
        tamper = APP.replace(
            "dispatch(5)",
            "def replacement(x,y):pass\nfirst.__code__ = replacement.__code__\ndispatch(5)",
        )
        self.assertFalse(claims(run(app=tamper)))

    def test_unrelated_set_member(self):
        good = run(other=WRITES)
        self.assertEqual(claims(good), GOOD)
        self.assertEqual(good["table"].count["registry_separate_attribute"], 1)
        for change in [
            WRITES.replace(
                "    pass", '    def __getattribute__(self,key): return __import__("builtins")'
            ),
            WRITES.replace("SimpleNamespace()", "external()"),
            WRITES.replace(
                "    pass", '    @property\n    def link(self):return __import__("builtins")'
            ),
        ]:
            with self.subTest(other=change):
                self.assertFalse(claims(run(other=change)))

    def test_restore(self):
        log = run(other={"bridge": BRIDGE, "keeper": RESTORE})
        self.assertEqual(claims(log), {"app.first", "app.second"})
        self.assertEqual(log["table"].count["registry_skip_restore_lifetime"], 1)
        for e in log["claims"]:
            self.assertIn("restore", [x.operation for x in e.proof.path])

    def test_no_dominance(self):
        for bridge, keeper in [
            (BRIDGE.replace("import app", ""), RESTORE),
            (BRIDGE, RESTORE.replace(" = old", " = set()")),
            (BRIDGE, RESTORE.replace("        yield", "        old.clear()\n        yield")),
            (BRIDGE, RESTORE.replace("    old = set", "    old = list")),
            (BRIDGE, RESTORE.replace("    old = set", "    lower = core._handlers\n    old = set")),
        ]:
            with self.subTest(bridge=bridge, keeper=keeper):
                log = run(other={"bridge": bridge, "keeper": keeper})
                self.assertFalse(claims(log), dict(log["table"].count))


cases = {}


def external(label, body, prefix="import builtins as b\n"):
    cases[label] = dict(
        other=prefix + body, app=APP.replace("dispatch(5)", "import extra\ndispatch(5)")
    )


def app(label, line):
    cases[label] = dict(app=APP.replace("dispatch(5)", line + "\ndispatch(5)"))


def core(label, line):
    cases[label] = dict(core=line + "\n" + CORE)


def fixtures():
    for tag, cmd in [
        ("attr_alias", "b.set=list"),
        ("dict_keys", 'vars(b)["set"] = list'),
        ("dict_alias", 'alias=b.__dict__\nalias["set"]=list'),
        ("dict_attr", "b.__dict__.update(set=list)"),
        ("attr_unbound", 'key="set"\nsetattr(b,key,list)'),
        ("attr_concat", 'setattr(b,"s"+"et",list)'),
        ("dict_indirect", 'alias=vars(b)\nalias.update({"set":list})'),
        ("attr_indirect", "alias=b\nalias.set = list"),
        ("module_lookup", 'import sys\nsys.modules["builtins"].__dict__.update(set=list)'),
        ("setitem", 'b.__dict__.__setitem__("set",list)'),
        ("builtin_reflect", 'getattr(b,"__dict__")["set"]=list'),
        ("attr_star", 'args=(b,"set",list)\nsetattr(*args)'),
        ("attr_method", 'b.__setattr__("set",list)'),
        ("del_unknown", 'x="set"\ndelattr(b,x)'),
        ("builtin_alias", 'mod=__builtins__\nmod["set"]=list'),
        ("global_closure", 'def mutate(mod):\n    vars(mod)["set"]=list\nmutate(b)'),
        ("loaded_builtins", 'vars(__import__("builtins"))["set"] = list'),
    ]:
        external(tag, cmd)
    for tag, cmd in [
        ("pop_builtin", 'vars(__builtins__).pop("set")'),
        ("module_update", "globals().update(set=list)"),
        ("module_alias", 'here=globals()\nhere["set"]=list'),
        ("global_only", "global set\nset=list"),
        ("module_vararg", "from extra import *"),
    ]:
        core(tag, cmd)
    for tag, cmd in [
        ("mutate_foreign", "import app\napp.first.__code__=other.__code__"),
        ("mutable_function", "from app import first\nfirst.__code__=other.__code__"),
    ]:
        external(tag, "def other(x,y):pass\n" + cmd, prefix="")
    for tag, cmd in [
        ("registry_alias", "from core import _handlers as keep\nkeep.clear()"),
        ("registry_key", 'import core\nkey="_handlers"\ngetattr(core,key).clear()'),
        ("registry_broken", 'import core\nvars(core)["_handlers"]=set()'),
        ("registry_rebind", "import core\nvars(core).update(_handlers=set())"),
        ("registry_iadd", "import core\ncore.__dict__.clear()"),
        ("registry_assign", "import core\ncore._handlers=set()"),
    ]:
        app(tag, cmd)
    for tag, cmd in [
        ("clear_after", "    _handlers.clear()"),
        ("star_insert", "    return _handlers.__getitem__(fn)"),
    ]:
        cases[tag] = dict(core=CORE.replace("    return fn", cmd))
    cases["foreign_owner"] = dict(other=WRITES.replace("def fixture():", "def fixture(Holder):"))
    cases["factory_override"] = dict(
        other="import builtins,types\ntypes.SimpleNamespace=lambda: builtins\n"
        + WRITES
        + "\nfixture()"
    )
    cases["owner_get_override"] = dict(
        other=WRITES
        + "\nimport builtins\nHolder.__getattribute__=lambda self,s:builtins\nfixture()"
    )
    cases["owner_meta"] = dict(
        other=WRITES.replace(
            "class Holder:",
            'class Meta(type):\n    def __call__(cls):return __import__("builtins")\n'
            "class Holder(metaclass=Meta):",
        )
        + "\nfixture()"
    )
    cases["owner_decorator"] = dict(
        other=WRITES.replace(
            "class Holder:",
            'def maker(x):return lambda:__import__("builtins")\n@maker\nclass Holder:',
        )
        + "\nfixture()"
    )
    pre = APP.replace("dispatch(5)", "")
    cases["wrap_early"] = dict(
        app=pre.replace(
            "@register\ndef first", "def invoke():dispatch(5)\ninvoke()\n@register\ndef first"
        )
    )
    cases["ifzero_early"] = dict(
        app=pre.replace("@register\ndef first", "dispatch(5)\n@register\ndef first")
        + "\nif 0:dispatch(5)"
    )
    cases["module_order"] = dict(app=pre, core=CORE + "\ndispatch(5)\n")
    cases["drop_unreachable"] = dict(
        app=APP.replace("register(nested)", "return\n    register(nested)")
    )
    cases["drop_except"] = dict(
        app=APP.replace("register(nested)", "raise StopIteration\n    register(nested)")
    )
    cases["upper_alias"] = dict(core=CORE.replace("_handlers", "HANDLERS"))
    cases["open_alias"] = dict(core=CORE.replace("_handlers", "active"))
    cases["all_alias"] = dict(core=CORE + '\n__all__=["_handlers"]\n')
    cases["reuse_payload"] = dict(core=CORE.replace("action(value)", "action(action)"))
    return cases


class TestAttestation(unittest.TestCase):
    def test_namespace_and_timing(self):
        records = fixtures()
        self.assertEqual(len(records), 46)
        expected = set(GOOD) - {"app.enable.<locals>.nested"}
        for tag, kw in records.items():
            with self.subTest(tag=tag):
                want = expected if tag in ("drop_unreachable", "drop_except") else set()
                self.assertEqual(claims(run(**kw)), want)

    def test_unrelated_namespace(self):
        # Reading a normal builtin member does not compromise the namespace.
        for code in [
            "import builtins as b\na=b.len",
            "import builtins as b\nresult=b.max([1])",
            "from builtins import any\nflag=any(())",
        ]:
            with self.subTest(code=code):
                self.assertEqual(claims(run(other=code)), GOOD)

    def test_unrelated_program(self):
        other = """class Other:
    def __init__(self):
        self.name = None
    def setter(self):
        setattr(self,"name",2)
"""
        self.assertEqual(claims(run(other=other)), GOOD)
