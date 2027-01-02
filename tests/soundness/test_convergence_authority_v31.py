"""Synthetic, source-only counterexamples for physical witness admission."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from unittest.mock import patch

import pytest

from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.gates import witness_tuple_registry_v31 as tuples
from pythonstan.tcb_core.gates.witness_reaching_v31 import Authority
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import Table
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from tests.soundness.test_class_alias_v31 import APP as ALIAS_APP
from tests.soundness.test_class_alias_v31 import CORE as ALIAS
from tests.soundness.test_registry_dispatch_v31 import APP as REG_APP
from tests.soundness.test_registry_dispatch_v31 import CORE as REG
from tests.soundness.test_s6t_operator import BASE as OP
from tests.soundness.test_s6t_operator import ENTRY as OP_APP
from tests.soundness.test_tuple_registry_v31 import APP, CORE

WRITER = """
class Other:
    def change(self): self.rows=()
"""
DIAMOND = "\nclass Both(Lookup, Other): pass\n"
DIRECT = """
class Victim:
    def run(self): return 7
def main():
    obj = Victim()
    EDIT
    return obj.run()
main()
"""
FIELD = """
class Child:
    def run(self): return 4
class Holder:
    def __init__(self):
        self.item = Child()
def main():
    obj = Holder()
    EDIT
    return obj.item.run()
main()
"""
LOCAL = FIELD.replace("    def __init__(self):\n        self.item = Child()", "    pass").replace(
    "    EDIT", "    obj.item = Child()\n    EDIT"
)


def solve(core, app="", other="", *, closed=False, operator=False, demand=True):
    saved = {}
    supplement = publication.registry.supplement

    def capture(ctx, table):
        saved.update(ctx=ctx, table=table)
        supplement(ctx, table)

    plan = FixpointPlan(
        positive_events=True, independent_stages=True, decorated_seeds=True,
        demand_property_calls=demand, operator_checks=16 if operator else 0,
    )
    extra = {"entry_point_discovery": EntryPointDiscoveryMode.MODULE_TOP_ONLY} if closed else {}
    opts = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True, **extra)
    with TemporaryDirectory() as folder:
        for name, src in (("core", core), ("app", app), ("other", other)):
            if src:
                (Path(folder) / f"{name}.py").write_text(src)
        with patch.object(publication.registry, "supplement", capture):
            out = DemandDrivenOrchestrator().run_project(
                str(folder), enable_local_refine=False, enable_smt=False, enable_backfill=False,
                max_refinement_queries=0, pointer_opts=opts,
            )
    result = publication.current(out.pt_solver)
    assert result and result.revision is out.pt_solver.settled_publication()
    return saved["ctx"], saved["table"]


def check(table, target, physical, *, novel=False):
    found = [e for e in table.events.values() if table.world.units[e.target].qualname == target]
    assert len(found) == 1, (target, table.count)
    event = found[0]
    if novel:
        assert (event.site, target) not in table.ev.exact
    assert event.exact is physical
    if physical:
        assert event.proof.request is None
        assert event.receiver.ident in table.world.ctx.s._slot(event.proof.anchor).v_exact
    else:
        assert event.receiver.ident is None
        assert event.proof.anchor is None
        assert event.proof.allocation is None
    return event


def callbacks(table, physical):
    for key in ("low", "high"):
        check(table, f"core.Lookup.{key}", physical, novel=True)


@pytest.mark.parametrize("variant,actual", [
    ("clean", True), ("open", False), ("open_diamond", False), ("unbound", False),
    ("closed_diamond", False), ("closed_disjoint", True), ("different_key", True),
])
def test_tuple_store_families(variant, actual):
    core, app = CORE, APP
    closed = variant.startswith("closed")
    if variant not in ("clean", "different_key"):
        core += WRITER
    if variant.endswith("diamond"):
        core += DIAMOND
    if closed:
        core += "\nOther().change()\n"
    if variant == "unbound":
        app = APP.replace("value =", "from core import Other\nOther.change(obj)\nvalue =")
    other = WRITER.replace("self.rows", "self.unrelated") if variant == "different_key" else ""
    callbacks(solve(core, app, other, closed=closed)[1], actual)


@pytest.mark.parametrize("suite", ["if False:", "while False:", "def dormant():", "def cycle():"])
@pytest.mark.parametrize("alias", [True, False])
def test_activation_chain(suite, alias):
    core, app = (ALIAS, ALIAS_APP) if alias else (CORE, APP)
    head, body = app.strip().split("\n", 1)
    if suite == "def cycle():":
        body += "\ncycle()"
    entry = head + "\n" + suite + "\n" + indent(body, "    ") + "\n"
    table = solve(core, entry)[1]
    if alias:
        check(table, "core.Factory.__init__", False, novel=True)
    else:
        callbacks(table, False)


@pytest.mark.parametrize("outer,expected", [
    ("", False), ("def outer():\n    inner()\n", False),
    ("def outer():\n    inner()\nouter()\n", True), ("inner()\n", True),
])
def test_only_consumer_is_dormant(outer, expected):
    entry = APP.replace("value =", "def inner():\n    value =") + outer
    callbacks(solve(CORE, entry)[1], expected)


def test_independent_live_candidate_can_rescue_a_stale_receiver():
    entry = APP.replace("obj =", "def dormant():\n    obj =").replace("value =", "    value =")
    entry += "\nobj=Lookup()\nvalue=obj.select(3)\n"
    callbacks(solve(CORE, entry)[1], True)


@pytest.mark.parametrize("activated", [False, True])
def test_operator_entry(activated):
    source = OP + (OP_APP if activated else OP_APP.replace("\nact()", ""))
    check(solve(source, operator=True)[1], "core.Box.reveal", activated, novel=True)


def test_registry_uses_predecoration_slots():
    _, table = solve(REG, REG_APP)
    for key in ("first", "second", "enable.<locals>.nested"):
        check(table, "app." + key, True, novel=True)


@pytest.mark.parametrize("source,owner,label,target", [
    (DIRECT, "Victim", "run", "core.Victim.run"),
    (FIELD, "Holder", "item", "core.Child.run"),
    (LOCAL, "Holder", "item", "core.Child.run"),
])
@pytest.mark.parametrize("kind,actual", [
    ("clear", True), ("open", False), ("unbound", False), ("diamond", False), ("disjoint", True)
])
def test_direct_or_loaded_receiver(source, owner, label, target, kind, actual):
    prefix = WRITER.replace("self.rows", "self." + label) if kind != "clear" else ""
    edit = "pass"
    if kind in ("diamond", "disjoint"):
        edit = "Other().change()"
    if kind == "unbound":
        edit = "Other.change(obj)"
    if kind == "diamond":
        source += DIAMOND.replace("Lookup", owner)
    _, table = solve(prefix + source.replace("EDIT", edit), closed=kind != "open")
    event = check(table, target, actual)
    if actual and source != DIRECT:
        steps = [x.operation for x in event.proof.path]
        assert "store" in steps and "load" in steps


@pytest.mark.parametrize("demand", [False, True])
@pytest.mark.parametrize("mutation", [
    "Victim.run = None", "obj.run = None", "setattr(obj, 'run', None)",
])
def test_instance_and_class_replacement(mutation, demand):
    _, table = solve(DIRECT.replace("EDIT", mutation), demand=demand)
    check(table, "core.Victim.run", False)


def test_no_fallback_when_the_named_field_already_exists():
    source = """
class Example:
    def __getattr__(self, key): return None
    def use(self):
        self.x = 1
        return self.x
Example().use()
"""
    _, table = solve(source)
    check(table, "core.Example.__getattr__", False)


def snapshot(s):
    return s.settled_publication(), s._intern.slot_count(), s._intern.atom_count(), frozenset(s._vals.items())


@pytest.mark.parametrize("subject", ["constructor", "selection", "store", "read", "bound"])
def test_missing_or_synthetic_physical_support(subject):
    ctx, table = solve(CORE, APP)
    callbacks(table, True)
    event = check(table, "core.Lookup.low", True)
    s = ctx.s
    site = {
        "constructor": event.proof.allocation,
        "selection": next(i for i, q in table.ev.exact if q == "core.Lookup.select"),
        "store": next(p.site for p in event.proof.path if p.operation == "store"),
        "read": next(p.site for p in event.proof.path if p.operation == "tuple_read"),
        "bound": next(p.site for p in event.proof.path if p.operation == "method"),
    }[subject]
    kind = {"store": ConstraintKind.STORE_ATTR, "read": ConstraintKind.LOAD_ATTR,
            "bound": ConstraintKind.LOAD_ATTR}.get(subject, ConstraintKind.CALL)
    changed = [
        replace(row, synthetic_entry=True) if row.stmt_id == site and row.kind is kind else row
        for row in s._dynamic
    ]
    assert list(s._dynamic) != changed
    initial = snapshot(s)
    with patch.object(s, "_dynamic", changed):
        probe = Table(table.world, table.ev)
        tuples.supplement(ctx, probe)
        check(probe, "core.Lookup.low", False)
        check(probe, "core.Lookup.high", subject == "bound")
    assert snapshot(s) == initial
    # A replay on the original graph must recover the same physical witnesses.
    replay = Table(table.world, table.ev)
    tuples.supplement(ctx, replay)
    callbacks(replay, True)
    assert snapshot(s) == initial


def test_raw_load_anchor_cannot_bypass_a_missing_store():
    ctx, table = solve(FIELD.replace("EDIT", "pass"), closed=True)
    event = check(table, "core.Child.run", True)
    store = next(x.site for x in event.proof.path if x.operation == "store")
    fresh = [row for row in ctx.s._dynamic if row.stmt_id != store]
    with patch.object(ctx.s, "_dynamic", fresh):
        replay = Search(table.world, table.ev).run(())
        check(replay, "core.Child.run", False)


@pytest.mark.parametrize("steps,expected", [
    ("obj=Lookup()\nx=obj\nx.select(5)", True),
    ("obj=Lookup()\nx=obj\nx=None\nx.select(5)", False),
    ("obj=Lookup()\nobj=None\nobj.select(5)", False),
    ("obj.select(5)\nobj=Lookup()", False),
    ("obj=Lookup()\ncb=obj.select\ncb(5)", True),
    ("obj=Lookup()\ncb=obj.select\ncb=None\ncb(5)", False),
    ("obj=Lookup()\ndef invoke():obj.select(5)\ninvoke()", True),
    ("def invoke():obj.select(5)\ninvoke()\nobj=Lookup()", False),
    ("obj=Lookup()\nif False:x=obj\nx.select(5)", False),
    ("def invoke():\n    obj=Lookup()\n    obj.select(5)\ninvoke()", True),
    ("Lookup=None\nobj=Lookup()\nobj.select(5)", False),
])
def test_reaching_tuple_operand(steps, expected):
    _, table = solve(CORE, "from core import Lookup\n" + steps + "\n")
    callbacks(table, expected)


@pytest.mark.parametrize("live", [False, True])
def test_real_allocation_on_the_callers_own_receiver(live):
    app = """from core import Lookup
class Holder:
    def act(self):
        self.tag=1
        obj=Lookup()
        obj.select(5)
w=Holder()
w.act()
"""
    if not live:
        app = app.replace("w=Holder()", "if False:w=Holder()")
    callbacks(solve(CORE, app)[1], live)


@pytest.mark.parametrize("via,expected", [
    ("enable()", True), ("def wrap():enable()", False), ("def wrap():enable()\nwrap()", True),
])
def test_registry_must_have_real_caller_chain(via, expected):
    app = """
from core import dispatch, register
def enable():
    def nested(n): return n
    register(nested)
    dispatch(9)
"""
    _, table = solve(REG, app + via + "\n")
    check(table, "app.enable.<locals>.nested", expected, novel=True)


@pytest.mark.parametrize("replacement,physical", [
    ("obj=Victim()\n    return obj.run()", True),
    ("obj=Victim()\n    x=obj\n    return x.run()", True),
    ("obj=Victim()\n    x=obj\n    x=None\n    return x.run()", False),
    ("obj.run()\n    obj=Victim()", False),
])
def test_ordered_direct_method_operand(replacement, physical):
    raw = "obj = Victim()\n    EDIT\n    return obj.run()"
    source = DIRECT.replace(raw, replacement)
    check(solve(source)[1], "core.Victim.run", physical)


@pytest.mark.parametrize("decorator,params", [("staticmethod", ""), ("classmethod", "cls")])
def test_builtin_method_decorators_preserve_a_direct_grounded_call(decorator, params):
    decorated = DIRECT.replace("def run(self):", f"@{decorator}\n    def run({params}):")
    check(solve(decorated.replace("EDIT", "pass"))[1], "core.Victim.run", True)
    check(solve(decorated.replace("EDIT", "obj.run = None"))[1], "core.Victim.run", False)


def test_forwarded_constructor_argument():
    source = FIELD.replace("__init__(self)", "__init__(self, item)")
    source = source.replace("self.item = Child()", "self.item = item").replace("obj = Holder()", "obj = Holder(Child())")
    check(solve(source.replace("EDIT", "pass"), closed=True)[1], "core.Child.run", True)


def test_reaching_replays_only_at_a_current_signed_use():
    ctx, table = solve(CORE, APP)
    obj = check(table, "core.Lookup.low", True).receiver.ident
    caller, load = next((u, s) for u, s in table.world.layout.values()
                        if getattr(s, "attr_name", None) == "select")
    proof = Authority(table.world, table.ev)
    initial = snapshot(ctx.s)
    assert proof.reaches(caller, load.base_var, load, obj)
    assert not proof.reaches(caller, load.base_var, replace(load), obj)
    assert not proof.reaches(caller, load.base_var, load, None)
    assert not proof.reaches(caller, "undefined", load, obj)
    with patch.object(ctx.s, "settled_publication", return_value=None):
        assert not proof.reaches(caller, load.base_var, load, obj)
    with patch.object(ctx.s, "_constructed_instances", {}):
        assert not Authority(table.world, table.ev).reaches(caller, load.base_var, load, obj)
    assert snapshot(ctx.s) == initial


def test_global_replacement_cannot_activate_the_original_token():
    app = """from core import Lookup
def reset():
    global obj
    obj = None
obj = Lookup()
reset()
obj.select(5)
"""
    callbacks(solve(CORE, app)[1], False)
