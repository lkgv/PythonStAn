"""Native receiver witness tests without project dependencies."""

from __future__ import annotations

import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.tcb_core.gates import (
    witness_class_alias_v31 as alias,
    witness_publication_v31 as pub,
)
from pythonstan.tcb_core.gates.witness_table_v31 import Table
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import AdaptiveBitSet, ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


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


def run(core, app, *, enabled=True, other=None, library=False):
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
        added = [ev for ev in records.proof if ev.operation == "class_alias_init"]
        log.update(out=out, claims=added, edges=edges)
        return log


CORE = """
class Factory:
    def __init__(self, arg):
        self.arg = arg

class Holder:
    Factory = Factory

    def __init__(self, arg):
        self.instance = self.Factory(arg)
"""

APP = """
from core import Holder
obj = Holder(5)
"""


def solve(core=CORE, app=APP, *, enabled=True, other=None):
    return run(core, app, enabled=enabled, other=other)


def again(log):
    table = Table(log["table"].world, log["table"].ev)
    alias.supplement(log["ctx"], table)
    return table


def raw(log):
    s = log["out"].pt_solver
    return {
        (e.caller_scope, e.callee_qualname, e.callsite_line, e.provenance)
        for _, e in s.call_edges_by_statement()
    }


class Checks(unittest.TestCase):
    def test_graph_and_provenance(self):
        off = solve(enabled=False)
        data = solve()
        self.assertEqual(len(data["claims"]), 1)
        ev = data["claims"][0]
        s = data["out"].pt_solver
        self.assertTrue(ev.exact)
        self.assertIsNone(ev.proof.request)
        self.assertEqual(ev.proof.path[2].operation, "class_global")
        self.assertIn(ev.receiver.ident, s._slot(ev.proof.anchor).v_exact)
        self.assertNotIn(ev.site, data["table"].ev.closed)
        self.assertEqual(
            raw(data) - raw(off), {("core.Holder.__init__", "core.Factory.__init__", 10, "Exact")}
        )
        self.assertEqual(
            data["edges"] - off["edges"],
            {("core.Holder.__init__", "core:Factory.__init__", 10, "Exact")},
        )
        self.assertEqual(s._vals, off["out"].pt_solver._vals)

    def test_multiple_inheritance(self):
        other = CORE.replace("class Holder:", "class A: pass\nclass B: pass\nclass Holder(A, B):")
        self.assertEqual(len(solve(other)["claims"]), 1)
        other = CORE.replace("class Factory:", "class Base: pass\nclass Factory(Base):")
        self.assertEqual(len(solve(other)["claims"]), 1)

    def test_alias_and_calls(self):
        changes = [
            ("Factory = Factory", "Factory = None"),
            ("Factory = Factory", "Factory = object\n    Factory = Factory"),
            ("Factory = Factory", "Factory = Factory\n    Factory = object"),
            ("Factory = Factory", "if False: Factory = Factory"),
            ("Factory = Factory", 'locals()["Factory"] = object\n    Factory = Factory'),
            ("Factory = Factory", "Factory = Factory\n    del Factory"),
            ("self.instance =", "self.Factory = object\n        self.instance ="),
            ("self.instance =", 'setattr(self, "Factory", object)\n        self.instance ='),
            ("self.instance =", 'self.__dict__["Factory"] = object\n        self.instance ='),
            ("self.instance =", "if False: self.instance ="),
            ("self.Factory(arg)", "self.Factory()"),
            ("self.Factory(arg)", "self.Factory(arg, unknown=arg)"),
            ("self.Factory(arg)", "self.Factory(*arg)"),
            ("self.Factory(arg)", "self.Factory(**arg)"),
            ("class Factory:", "class Factory:\n    def __new__(cls, arg): return None"),
            ("class Factory:", "class Factory:\n    def __init_subclass__(cls): pass"),
            ("class Holder:", "class Holder:\n    def __getattribute__(self, x): return object"),
            ("class Holder:", "class Holder:\n    def __setattr__(self, name, val): pass"),
            ("class Holder:", "class Met(type): pass\nclass Holder(metaclass=Met):"),
            ("class Factory:", "def outer(cls): return object\n@outer\nclass Factory:"),
            ("class Holder:", "Factory = object\nclass Holder:"),
        ]
        for old, new in changes:
            self.assertIn(old, CORE)
            with self.subTest(new=new):
                self.assertFalse(solve(CORE.replace(old, new))["claims"])
        for other in [
            "import core\ncore.Holder.Factory = object",
            "import app\napp.obj.Factory = object",
            'import core\nsetattr(core.Holder, "Factory", object)',
        ]:
            with self.subTest(other=other):
                self.assertFalse(solve(other=other)["claims"])

    def test_no_instance_or_no_class(self):
        self.assertFalse(solve(app="from core import Holder\n")["claims"])
        data = solve()
        s = data["out"].pt_solver
        table = data["table"]
        ev = data["claims"][0]
        unit = table.world.units[table.world.units[ev.target].parent_scope_id]
        module = table.world.units[unit.parent_scope_id]
        idx = s._intern._slot_map[ids.make_var_slot_desc(module.scope_id, "Factory")]
        original = s._slot(idx)
        marker = next(iter(original.v_exact))
        choices = [
            Value.bottom(),
            Value(v_heur=AdaptiveBitSet.singleton(marker)),
            original.join(Value(v_heur=AdaptiveBitSet.singleton(ids.NONE_ATOM_ID)), s._norm),
            Value.from_exact_atom(ids.NONE_ATOM_ID),
        ]
        for value in choices:
            s._vals[idx] = value
            self.assertFalse(again(data).events)
        s._vals[idx] = original
        self.assertTrue(again(data).events)
        before = table.ev
        table.ev = replace(before, anchors={})
        self.assertFalse(again(data).events)
        table.ev = replace(before, closed={ev.site})
        self.assertFalse(again(data).events)
        table.ev = replace(before, polluted={"core"})
        self.assertFalse(again(data).events)
        table.ev = before
        s._frames.active.add(ev.host)
        self.assertFalse(again(data).events)
        s._frames.active.discard(ev.host)
        self.assertTrue(again(data).events)

    def test_retraction(self):
        data = solve()
        s = data["out"].pt_solver
        event = data["claims"][0]
        cert = s._intern.alloc_cert_id()
        s.add_base_fact(event.proof.anchor, Value.from_exact_atom(ids.NONE_ATOM_ID), cert)
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(x[0] == "core.Holder.__init__" for x in raw(data)))
        s.solve_to_fixpoint()
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(x[0] == "core.Holder.__init__" for x in raw(data)))
        s.invalidate_certificate(cert)
        self.assertIsNone(pub.current(s))


def adverse_examples():
    insert = "self.instance ="

    def early(txt):
        return CORE.replace(insert, txt + "\n        " + insert)

    def change(txt):
        return CORE.replace("Factory = Factory", txt + "\n    Factory = Factory")

    for name, prog in [
        ("late-replace", CORE + "\nHolder.Factory = int\n"),
        ("name-mutation", CORE + "\nFactory.__init__ = lambda self,arg: None\n"),
        ("name-mutation-alias", CORE + "\nF=Factory\nF.__init__ = lambda self,arg: None\n"),
        (
            "type-dunder-direct",
            CORE + '\ntype.__setattr__(Factory,"__init__", lambda self,arg: None)\n',
        ),
        ("owner-alias", early("tmp=self\n        tmp.Factory = int")),
        ("owner-dict-alias", early('tmp=self\n        tmp.__dict__["Factory"] = int')),
        ("owner-dict-proxy", early('object.__getattribute__(self,"__dict__")["Factory"] = int')),
        ("target-deletion", early("del Factory.__init__")),
        ("class-widget", early("type(self).Factory = str")),
        (
            "holder-hook",
            CORE.replace(
                "class Holder:",
                "class Hook:\n    def __init_subclass__(cls): cls.Factory = int\n"
                "class Holder(Hook):",
            ),
        ),
        ("holder-scope-star", change("global Factory")),
        ("local-exec", change('exec("Factory=int")')),
        ("local-alias", change('d=locals()\n    d["Factory"] = int')),
        ("local-eval", change('eval("locals()")["Factory"]=int')),
        ("local-ann", change("Factory: int = int")),
        ("local-import", change("from builtins import int as Factory")),
        (
            "class-module-override",
            CORE.replace("class Holder:", 'globals()["Factory"] = int\nclass Holder:'),
        ),
        ("class-module-direct", CORE.replace("class Holder:", "Factory = int\nclass Holder:")),
        (
            "class-module-indirect",
            CORE.replace(
                "class Holder:",
                "def change():\n    global Factory\n    Factory=int\nchange()\nclass Holder:",
            ),
        ),
        (
            "fn-local-default",
            CORE.replace(
                "Factory = Factory",
                'def changed(x=locals().__setitem__("Factory",int)): pass\n    Factory = Factory',
            ),
        ),
        ("factory-late-subclass", CORE + "\nclass Runner(Holder):\n    Factory=int\n"),
        ("factory-sync-generator", CORE.replace("self.arg = arg", "yield arg")),
        ("alias-duplicate", change("Factory = object")),
        ("alias-new-swap", CORE + "\nFactory.__new__=lambda cls,a:None\n"),
        ("alias-conditional", CORE.replace("Factory = Factory", "if 0: Factory=Factory")),
    ]:
        goal = "allow" if name == "factory-late-subclass" else "deny"
        yield name, "alias", prog, APP, None, goal
    for name, extra in [
        ("alias-del", "import core\ndel core.Factory.__init__"),
        ("alias-external", "import core\ncore.Factory.__init__=lambda self,x:None"),
        (
            "alias-function",
            "import core\ndef change(t): t.__init__=lambda self,x:None\nchange(core.Factory)",
        ),
    ]:
        yield name, "alias", CORE, APP, extra, "deny"
    for name, prog in [
        ("alias-owner-late-hook", CORE + "\nHolder.__getattribute__ = lambda self,key: int\n"),
        ("alias-owner-meta-write", CORE + '\ntype.__setattr__(Holder,"Factory", int)\n'),
        ("alias-computed", CORE + '\nx="Factory"\nsetattr(Holder,x,int)\n'),
        (
            "alias-function-init",
            CORE + "\ndef edit(x):x.__init__=lambda self,a:None\nedit(Factory)\n",
        ),
        (
            "alias-getattribute",
            CORE + "\ndef alter(klass):klass.__getattribute__=lambda self,key:int\nalter(Holder)\n",
        ),
    ]:
        yield name, "alias", prog, APP, None, "deny"


class Counterexamples(unittest.TestCase):
    def test_adverse_examples(self):
        total = 0
        for tag, _, program, entry, extra, goal in adverse_examples():
            total += 1
            with self.subTest(tag=tag):
                log = solve(program, entry, other=extra)
                targets = {log["table"].world.units[e.target].qualname for e in log["claims"]}
                if goal == "allow":
                    self.assertTrue(targets)
                elif goal == "drop_low":
                    self.assertNotIn("core.Lookup.low", targets)
                else:
                    self.assertEqual(goal, "deny")
                    self.assertFalse(targets)
        self.assertEqual(total, 33)


def borrowed_class_cases():
    for k, owner, member, newvalue in [
        ("factory", "Holder", "Factory", "int"),
        ("lookup", "Holder", "__getattribute__", "lambda s,k:int"),
    ]:
        old = CORE
        for reason, fmt in [
            (
                "disjoint",
                "class Other:\n    def rewrite(self):self.{member} = {newvalue}\n"
                "Other.rewrite({owner})",
            ),
            (
                "from-builtins",
                'from builtins import setattr as update\nupdate({owner}, "{member}", {newvalue})',
            ),
            ("alias-update", 'update=setattr\nupdate({owner}, "{member}", {newvalue})'),
            ("computed", 'field="{member}"\nsetattr({owner},field,{newvalue})'),
            (
                "computed-helper",
                'def update(t,f,v):setattr(t,f,v)\nupdate({owner},"{member}",{newvalue})',
            ),
            ("computed-owner", 'T={owner}\nkey="{member}"\nsetattr(T,key,{newvalue})'),
            ("dunder-alias", 'T={owner}\ntype.__setattr__(T,"{member}",{newvalue})'),
            (
                "dunder-helper",
                'def update(t,f,v):type.__setattr__(t,f,v)\nupdate({owner},"{member}",{newvalue})',
            ),
            ("string-fold", 'setattr({owner}, "{member}" + "", {newvalue})'),
            ("internal-rebind", "def rebind(base={owner}):base.{member}={newvalue}\nrebind()"),
            ("copy-through-list", "vals=[{owner}]\nvals[0].{member}={newvalue}"),
            ("simple-property", "{owner}.{member}=property(lambda x:int)"),
            ("bound-helper", "def update(x):\n    x.{member}={newvalue}\nupdate({owner})"),
        ]:
            program = old + "\n" + fmt.format(owner=owner, member=member, newvalue=newvalue) + "\n"
            yield k, reason, program, None
    for pre, helper in [
        ("dict-update", "obj.__dict__.update(Factory=int)"),
        ("direct-map", "vars(obj).update(Factory=int)"),
        ("proxy-setitem", 'object.__getattribute__(obj,"__dict__")["Factory"]=int'),
        ("helper-constant", 'setattr(obj,"Factory",int)'),
        ("helper-computed", 'field="Factory"\n    setattr(obj, field, int)'),
        ("bound-setter", 'obj.__setattr__("Factory",int)'),
        ("statement", "obj.Factory=int"),
    ]:
        code = (
            "def mutate(obj):\n    "
            + helper
            + "\n"
            + CORE.replace("self.instance =", "mutate(self)\n        self.instance =")
        )
        yield "instance", pre, code, None


class OwnershipTests(unittest.TestCase):
    def test_borrowed_receivers(self):
        total = 0
        for tag, reason, program, other in borrowed_class_cases():
            total += 1
            with self.subTest(tag=tag, reason=reason):
                data = solve(core=program, other=other)
                goals = {data["table"].world.units[e.target].qualname for e in data["claims"]}
                self.assertNotIn("core.Factory.__init__", goals)
        self.assertEqual(total, 33)

    def test_handoff_after_lookup(self):
        src = CORE + "\n        save(self)\n\ndef save(obj): return obj\n"
        data = solve(src)
        self.assertEqual(len(data["claims"]), 1)
