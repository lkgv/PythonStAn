"""Native immutable callback tests without project dependencies."""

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
    witness_tuple_registry_v31 as tuples,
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
        added = [ev for ev in records.proof if ev.operation == "tuple_registry"]
        log.update(out=out, claims=added, edges=edges)
        return log


CORE = """
class Lookup:
    def __init__(self):
        self.rows = ((1, self.low), (2, self.high))

    def select(self, key):
        for token, action in self.rows:
            matched = token.__eq__(key)
            if matched:
                return action(key)
        return key

    def low(self, k):
        return k + 1

    def high(self, k):
        return k - 1
"""

APP = """
from core import Lookup
obj = Lookup()
value = obj.select(4)
"""

TARGETS = {"core.Lookup.low", "core.Lookup.high"}


def solve(core=CORE, app=APP, *, enabled=True, other=None):
    return run(core, app, enabled=enabled, other=other)


def names(table):
    return {
        table.world.units[e.target].qualname
        for e in table.events.values()
        if e.operation == "tuple_registry"
    }


def again(log):
    table = Table(log["table"].world, log["table"].ev)
    tuples.supplement(log["ctx"], table)
    return table


def raw(log):
    s = log["out"].pt_solver
    return {
        (e.caller_scope, e.callee_qualname, e.callsite_line, e.provenance)
        for _, e in s.call_edges_by_statement()
    }


class Checks(unittest.TestCase):
    def test_physical_edges(self):
        off = solve(enabled=False)
        on = solve()
        actual = names(on["table"])
        self.assertEqual(actual, TARGETS)
        self.assertEqual(
            raw(on) - raw(off), {("core.Lookup.select", t, 10, "Exact") for t in TARGETS}
        )
        self.assertEqual(
            on["edges"] - off["edges"],
            {("core.Lookup.select", t.replace(".", ":", 1), 10, "Exact") for t in TARGETS},
        )
        self.assertFalse(raw(off) - raw(on))
        self.assertEqual(on["out"].pt_solver._vals, off["out"].pt_solver._vals)
        for ev in on["claims"]:
            self.assertTrue(ev.exact)
            self.assertIsNone(ev.proof.request)
            self.assertNotIn(ev.site, on["table"].ev.closed)
            self.assertIn(ev.receiver.ident, on["out"].pt_solver._slot(ev.proof.anchor).v_exact)
            self.assertGreaterEqual(ev.proof.allocation, 0)
            self.assertEqual(ev.proof.path[0].operation, "allocate")
            self.assertEqual(ev.proof.path[-1].site, ev.site)

    def test_argument_and_substitution(self):
        for old, new in [
            ("high(self, k)", "high(self, k, mode)"),
            ("2, self.high", "2, None"),
            ("def high(self, k):", "@staticmethod\n    def high(k):"),
        ]:
            with self.subTest(new=new):
                self.assertEqual(names(solve(CORE.replace(old, new))["table"]), {"core.Lookup.low"})
        reverse = CORE.replace(
            "(1, self.low), (2, self.high)", "(self.low, 1), (self.high, 2)"
        ).replace("for token, action", "for action, token")
        self.assertEqual(names(solve(reverse)["table"]), TARGETS)

    def test_rejections(self):
        variants = [
            ("((1, self.low), (2, self.high))", "[(1, self.low), (2, self.high)]"),
            ("self.rows =", "if False: self.rows ="),
            ("def select(self, key):", "def select(self, key):\n        self.rows = ()"),
            ("for token, action in self.rows:", "for token, action in self.missing:"),
            ("for token, action in self.rows:", "for token, action in reversed(self.rows):"),
            ("matched = token.__eq__(key)", "matched = False"),
            ("if matched:", "if False:"),
            ("return action(key)", "return action(*key)"),
            ("return action(key)", "action = self.low\n                return action(key)"),
            ("return action(key)", "return action(key, extra=key)"),
            ("def select(self, key):", "def select(self, key):\n        key = 4"),
            (
                "matched = token.__eq__(key)\n            if matched:\n"
                "                return action(key)",
                "return action(key)",
            ),
            (
                "class Lookup:",
                "class Lookup:\n    def __getattribute__(self, name):\n"
                "        return super().__getattribute__(name)",
            ),
            ("class Lookup:", "class Lookup:\n    def change(self, name): setattr(self, name, ())"),
            ("class Lookup:", "class Lookup:\n    def change(self): self.rows = ()"),
        ]
        for old, new in variants:
            with self.subTest(new=new):
                self.assertIn(old, CORE)
                self.assertFalse(solve(CORE.replace(old, new))["claims"])

    def test_no_instance(self):
        self.assertFalse(solve(app="from core import Lookup\n")["claims"])
        self.assertFalse(solve(app="from core import Lookup\nobj=Lookup()\n")["claims"])
        log = solve()
        table = log["table"]
        table.ev = replace(table.ev, anchors={})
        self.assertFalse(names(again(log)))

    def test_disjoint_or_unknown_stores(self):
        other = "class Unrelated:\n    def use(self): self.rows = ()"
        self.assertEqual(names(solve(other=other)["table"]), TARGETS)
        for other in [
            "import app\napp.obj.rows = ()",
            'import app\nsetattr(app.obj, "rows", ())',
            "import app\ndel app.obj.rows",
        ]:
            with self.subTest(other=other):
                self.assertFalse(solve(other=other)["claims"])

    def test_missing_row_and_sibling_rescue(self):
        log = solve()
        s = log["out"].pt_solver
        member = next(
            v
            for v in log["claims"]
            if log["table"].world.units[v.target].qualname == "core.Lookup.low"
        )
        uid = member.host
        s._frames.active.add(uid)
        self.assertFalse(names(again(log)))
        s._frames.active.discard(uid)
        use = member.proof.path[1]
        ctor, op = log["table"].world.layout[use.site]
        idx = s._intern._slot_map[ids.make_var_slot_desc(ctor.scope_id, op.target)]
        before = s._slot(idx)
        real = next(
            i
            for i in before.v_exact
            if s._intern.get_atom(i).receiver_atom == member.receiver.ident
        )
        s._vals[idx] = Value(v_heur=AdaptiveBitSet.singleton(real))
        self.assertEqual(names(again(log)), {"core.Lookup.high"})
        s._vals[idx] = before.join(
            Value(v_heur=AdaptiveBitSet.singleton(ids.NONE_ATOM_ID)), s._norm
        )
        self.assertEqual(names(again(log)), {"core.Lookup.high"})
        s._vals[idx] = before
        wrong = next(
            i
            for i in before.v_exact
            if s._intern.get_atom(i).receiver_atom != member.receiver.ident
        )
        s._vals[idx] = Value.from_exact_atom(wrong)
        self.assertEqual(names(again(log)), {"core.Lookup.high"})
        s._vals[idx] = before
        self.assertEqual(names(again(log)), TARGETS)

    def test_field_revision_and_quarantine(self):
        log = solve()
        s = log["out"].pt_solver
        event = log["claims"][0]
        slot = s._intern._slot_map[ids.make_field_slot_desc(event.receiver.ident, "rows")]
        old = s._slot(slot)
        s._vals[slot] = Value.bottom()
        self.assertFalse(names(again(log)))
        s._vals[slot] = old
        self.assertEqual(names(again(log)), TARGETS)
        table = log["table"]
        before = table.ev
        table.ev = replace(before, closed={event.site})
        self.assertFalse(names(again(log)))
        table.ev = replace(before, polluted={"core"})
        self.assertFalse(names(again(log)))
        table.ev = before
        cert = s._intern.alloc_cert_id()
        self.assertIsNotNone(pub.current(s))
        s.add_base_fact(slot, Value.from_exact_atom(ids.NONE_ATOM_ID), cert)
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(e[0] == "core.Lookup.select" for e in raw(log)))
        s.solve_to_fixpoint()
        self.assertIsNone(pub.current(s))
        self.assertFalse(any(e[0] == "core.Lookup.select" for e in raw(log)))
        s.invalidate_certificate(cert)
        self.assertIsNone(pub.current(s))


def adverse_examples():
    hints = "self.rows ="

    def prefix(txt):
        return CORE.replace(hints, txt + "\n        " + hints)

    for name, prog in [
        ("static-store", prefix("self.low=None")),
        ("static-property", CORE.replace("def low", "@property\n    def low")),
        ("delete-low", CORE + "\ndel Lookup.low\n"),
        ("replace-low", CORE + "\nLookup.low = lambda self,k: k\n"),
        ("replace-low-alias", CORE + "\nT=Lookup\nT.low = lambda self,k: k\n"),
        ("replace-low-type", CORE + '\ntype.__setattr__(Lookup, "low", lambda self,k:k)\n'),
        ("replace-low-forward", CORE + "\ndef edit(x):x.low = lambda self,k:k\nedit(Lookup)\n"),
        (
            "hidden-native",
            CORE.replace(
                "class Lookup:",
                "class M(type):\n    def __call__(cls): return object()\n"
                "class Lookup(metaclass=M):",
            ),
        ),
        (
            "inherited-setattr",
            CORE.replace(
                "class Lookup:",
                "class M:\n    def __setattr__(self,name,val): pass\nclass Lookup(M):",
            ),
        ),
        (
            "subclass-trap",
            CORE.replace(
                "class Lookup:",
                "class M:\n    def __init_subclass__(cls): cls.low = int\nclass Lookup(M):",
            ),
        ),
        ("second-store", CORE.replace("self.high))", "self.high))\n        self.rows=()")),
        ("masked-index", CORE.replace("for token, action", "for token, token")),
        (
            "inner-shadow",
            CORE.replace("matched = token", "action = token").replace("if matched:", "if action:"),
        ),
        (
            "loop-global",
            CORE.replace("for token, action", "global action\n        for token, action"),
        ),
        ("hidden-unbound", CORE.replace("return action(key)", "return (lambda: action(key))()")),
        ("empty-dispatch", CORE.replace("token.__eq__(key)", "token.__eq__(1)")),
        ("constant-predicate", CORE.replace("token.__eq__(key)", "True")),
        ("always-true", CORE.replace("token.__eq__(key)", "token.__eq__(token)")),
        ("empty-snapshot", CORE.replace("self.high))", "self.high))\n        self.rows = ()")),
        ("action-reassigned", CORE.replace("return action(key)", "return action((action:=None))")),
        (
            "unguarded-exit",
            CORE.replace(
                "matched = token.__eq__(key)\n            if matched:\n                ", ""
            ),
        ),
        (
            "uncallable-proxy",
            CORE.replace("matched = token.__eq__(key)", "matched = token.non_existent(key)"),
        ),
    ]:
        goal = (
            "drop_low"
            if name.startswith(("static-", "delete-low", "replace-low", "subclass-trap"))
            else "deny"
        )
        yield name, "tuple", prog, APP, None, goal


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
        self.assertEqual(total, 22)


def borrowed_class_cases():
    for k, owner, member, newvalue in [("method", "Lookup", "low", "int")]:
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
    for tag, prefix in [
        ("forwarded", "def edit(cls):\n    cls.low=int\nedit(core.Lookup)"),
        ("aliased", "holder=core.Lookup\nholder.low=int"),
        ("disjoint", "class Other:\n    def update(self):self.low=int\nOther.update(core.Lookup)"),
        ("builtins", 'from builtins import setattr as update\nupdate(core.Lookup,"low",int)'),
    ]:
        yield "method", "external-" + tag, CORE, "import core\n" + prefix


class OwnershipTests(unittest.TestCase):
    def test_borrowed_receivers(self):
        total = 0
        for tag, reason, program, other in borrowed_class_cases():
            total += 1
            with self.subTest(tag=tag, reason=reason):
                data = solve(core=program, other=other)
                goals = {data["table"].world.units[e.target].qualname for e in data["claims"]}
                self.assertNotIn("core.Lookup.low", goals)
        self.assertEqual(total, 17)
