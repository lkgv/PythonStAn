"""Synthetic frontend, evidence and publication controls. No generated code is executed."""

import ast
import hashlib
from dataclasses import replace

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.tcb_core.gates import witness_registered_descriptor_v31 as api
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_publication_v31 import materialize
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_world_v31 import World


def generated(cases):
    compiler = IRAndCFGBuilder()
    trees = []
    names = {}
    units = {}
    for mod, src in cases.items():
        path = mod.replace(".", "/") + ".py"
        tree = ast.parse(src, path)
        lowered = TACLoweringPass(path).lower_module(tree)
        scopes, _ = compiler.build_module(path, mod, src, lowered)
        units.update((u.scope_id, u) for u in scopes)
        trees.append((mod, tree, False))
        names[mod] = hashlib.sha256(src.encode()).hexdigest()
    return World(Lens.from_trees(trees, names), units, frozenset())


SOURCE = """from external import Slot
if runtime.version >= (1,0):
    class Slot(Slot):
        def __get__(self,instance,owner):
            return owner
class Provider:
    def contribute_to_class(self,model,name):
        setattr(model, name, Slot(self))
class Wrapped(Provider): pass
class Unrelated: pass
def create(factory):
    return factory()
class Parent:
    table=create(Wrapped)
class Child(Parent): pass
class Other:
    table=create(Unrelated)
def work():return Child.table
def skip():return Other.table
def unresolved(t):return t.table
"""


def inventory(src=SOURCE):
    return api.Inventory(generated({"entry": src}))


def proof(row):
    inst = row.install
    exact = frozenset(
        (
            (inst.install, inst.descriptor),
            (inst.constructor, inst.provider),
            (inst.assignment, inst.wrapper.qualname),
        )
    )
    anchors = {
        place: ((idx, 21, inst.provider, inst.constructor),)
        for idx, place in enumerate(inst.token_slots)
    }
    no = frozenset()
    return Evidence(anchors, {(inst.constructor, inst.provider): 21}, no, no, no, no, exact, no)


def test_one_typed_path():
    d = inventory()
    (row,) = d.offers()
    assert (row.address.scope, row.address.owner, row.address.provider) == (
        "entry.work",
        "entry.Parent",
        "entry.Wrapped",
    )
    assert row.address.target == "entry.Slot.__get__"
    assert not row.event.exact and row.event.receiver.ident is None
    assert materialize(d.w, row.event).provenance == "HeuristicSeed"
    assert not row.event.proof.anchor and row.event.proof.request is None
    assert row.event.proof.allocation is None
    assert {
        "conditional_contribution",
        "optional_descriptor",
        "imported_base",
        "conditional_setattr",
        "derived_model",
    } <= {s.operation for s in row.event.proof.path}


def test_dependency_withdrawal_and_merged_class_slots():
    d = inventory()
    (row,) = d.offers()
    base = proof(row)
    current = set(row.inputs)

    def check(data):
        return api._check(Search(d.w, data), row, lambda p, q: (p, q) in current)

    assert check(base) == "admitted"
    for pair in base.exact:
        assert check(replace(base, exact=base.exact - {pair})) == "missing_call"
    for place in row.install.token_slots:
        wrong = dict(base.anchors)
        wrong[place] = ((36, 27, "entry.Unrelated", row.install.constructor),)
        assert check(replace(base, anchors=wrong)) == "unsupported_field"
        wrong[place] += base.anchors[place]
        assert check(replace(base, anchors=wrong)) == "admitted"
    for item in row.inputs:
        current.remove(item)
        assert check(base) == "class_unavailable"
        current.add(item)
    assert check(replace(base, closed=frozenset((row.event.site,)))) == "duplicate_or_closed"
    assert check(replace(base, allocations={})) == "missing_allocation"


def test_no_foreign_construction_override_or_bad_argument():
    for altered in (
        SOURCE.replace("Slot(self)", "Slot(other)"),
        SOURCE.replace("model, name, Slot", "model, elsewhere, Slot"),
        SOURCE.replace("return factory()", "return foreign()"),
        SOURCE.replace("Parent): pass", "Parent): table=0"),
        SOURCE.replace("Child.table", "Child.no_table"),
        SOURCE.replace("Slot(Slot)", "Slot(External)"),
        SOURCE.replace("class Child(Parent)", "class Child(Other)"),
        SOURCE.replace(
            "Wrapped(Provider): pass",
            "Wrapped(Provider):\n    def contribute_to_class(self,model,name):return None",
        ),
        SOURCE.replace("instance,owner", "instance,owner,extra"),
        SOURCE.replace("    class Slot", "    Slot=other\n    class Slot"),
    ):
        assert not tuple(inventory(altered).offers())


def fixture():
    """Frontend-only test double for revision and class-slot reads."""
    from types import SimpleNamespace

    d = inventory()
    (row,) = d.offers()
    world = d.w
    facts = proof(row)
    version = object()
    instances = {}
    labels = {}
    values = {}
    for n, (place, cls) in enumerate(row.inputs):
        _, owner, key = place
        labels[api.ids.make_var_slot_desc(owner, key)] = n
        instances[n] = SimpleNamespace(kind=api.ids.AtomKind.CLASS, qualname=cls)
        values[n] = SimpleNamespace(v_exact=(n,), v_heur=(), omega_open=(100,))
    state = SimpleNamespace(
        _plan=SimpleNamespace(
            stage_one=True,
            positive_events=True,
            conditional_events=True,
            contributed_descriptors=True,
        ),
        _vals=values,
        _scopes=world.units,
        _budget_exhausted=False,
        settled_publication=lambda: version,
    )
    world.ctx = SimpleNamespace(
        s=state,
        by_stmt=dict(world.layout),
        signed=lambda q: world.keys[q][0] if len(world.keys[q]) == 1 else None,
        slots=SimpleNamespace(_slot_map=labels, get_atom=instances.__getitem__),
    )
    return Search(world, facts), row


def test_terminal_receipt_preserves_class_omega_and_has_no_authority():
    e, r = fixture()
    old = e.world.ctx.s._vals
    before = {k: (a.v_exact, a.v_heur, a.omega_open) for k, a in old.items()}
    assert not api.release(e, ())["added"]
    assert not api.release(e, (replace(r.address, digest="0" * 64),))["added"]
    assert not api.release(e, (r.address, object()))["added"]
    assert api.release(e, (r.address,))["added"] == 1
    assert not api.release(e)["added"]
    (event,) = e.table.events.values()
    assert event == r.event and event.receiver.ident is None and not event.exact
    assert (
        event.proof.anchor is None
        and event.proof.request is None
        and event.proof.allocation is None
    )
    assert not e.table.values and not e.table.links and not e.table.pending and not e.table.watch
    assert before == {k: (a.v_exact, a.v_heur, a.omega_open) for k, a in old.items()}


def test_changed_support_and_mixed_class_inputs_cannot_enable_release():
    e, r = fixture()
    ctx = e.world.ctx
    for value in ctx.s._vals.values():
        value.v_heur = (9,)
        assert not api.release(e)["added"]
        value.v_heur = ()
        was = value.v_exact
        value.v_exact = ()
        assert not api.release(e)["added"]
        value.v_exact = was
    for step in r.event.proof.path:
        here = ctx.by_stmt.pop(step.site)
        assert not api.release(e)["added"]
        ctx.by_stmt[step.site] = here
    ctx.s._budget_exhausted = True
    assert not api.release(e)["added"]
    ctx.s._budget_exhausted = False
    ctx.s.settled_publication = object
    assert api.release(e)["cancelled"] == 1 and not e.table.events


def test_replaced_protocol_is_not_a_signed_declaration():
    for src in [
        SOURCE + "Slot.__get__=override\n",
        SOURCE + 'OtherSlot=Slot\nsetattr(OtherSlot,"__get__",override)\n',
        SOURCE.replace("Slot(self))", "Slot(self))\n        setattr(model,name,None)"),
        SOURCE.replace("def work():", "Child.table=elsewhere\ndef work():"),
        SOURCE.replace(
            "class Wrapped(Provider): pass",
            "class Wrapped(Provider):\n    def __new__(cls):return None",
        ),
    ]:
        assert not tuple(inventory(src).offers())


def test_nonordinary_or_rebound_invocations_decline():
    for altered in [
        SOURCE.replace("def contribute_to_class", "async def contribute_to_class"),
        SOURCE.replace("def create", "async def create"),
        SOURCE.replace("if runtime.version >= (1,0):", "if 1 == 0:"),
        SOURCE.replace("return factory()", "yield 0\n    return factory()"),
        SOURCE.replace(
            "setattr(model, name, Slot(self))", "yield setattr(model, name, Slot(self))"
        ),
        SOURCE.replace(
            "class Wrapped(Provider): pass",
            "class Wrapped(Provider):\n    def __init__(self,p):pass",
        ),
        SOURCE.replace(
            "class Wrapped(Provider): pass",
            "class Wrapped(Provider):\n    async def __init__(self):pass",
        ),
        SOURCE.replace(
            "class Wrapped(Provider): pass", "class Wrapped(Provider):\n    __init__=foreign"
        ),
        SOURCE.replace("def __get__", "async def __get__"),
        SOURCE.replace("def __get__", "async def __init__(self,manager):pass\n        def __get__"),
        SOURCE.replace("if runtime.version >= (1,0):", "if False:"),
        SOURCE.replace("if runtime.version >= (1,0):", "if enabled():"),
        SOURCE.replace("def work():return Child.table", "def work(Child):return Child.table"),
        SOURCE.replace(
            "def work():return Child.table", "def work():\n    if False:return Child.table"
        ),
        SOURCE.replace("def work():return Child.table", "def work():Child.table=other"),
        SOURCE + "Wrapped.__init__=foreign\n",
        SOURCE + "Wrapped.__bases__=(Unrelated,)\n",
        SOURCE + "Child.__bases__=(Other,)\n",
    ]:
        assert not tuple(inventory(altered).offers()), altered


def test_opt_in_stopped_or_polluted_snapshots_abstain():
    e, _ = fixture()
    for key in ("contributed_descriptors", "conditional_events", "positive_events", "stage_one"):
        plan = e.world.ctx.s._plan
        setattr(plan, key, False)
        assert not api.release(e) and not e.table.events
        setattr(plan, key, True)
    e.table.stop = True
    assert not api.release(e) and not e.table.events
    e.table.stop = False
    e = Search(e.world, replace(e.ev, polluted=frozenset(("entry",))))
    assert api.release(e)["stale"] == 1 and not e.table.events


def test_direction_rebinds_scope_numbers_and_declines_file_changes():
    a = inventory()
    (addr,) = api.catalog(a.w)
    p = generated({"prefix": "class Prelude:pass\n", "entry": SOURCE})
    (changed,) = api.Inventory(p).offers()
    assert changed.address == addr
    (original,) = a.offers()
    assert changed.event.site != original.event.site
    assert changed.event.host != original.event.host
    (other,) = api.catalog(inventory(SOURCE + "# Add a declaration\nflag=1\n").w)
    assert addr.span == other.span and addr.scope == other.scope and other.digest != addr.digest


def test_newly_settled_revision_or_changed_search_facts_revoke_old_search():
    e, _ = fixture()
    state = e.world.ctx.s
    new = object()
    state.settled_publication = lambda: new
    assert api.release(e)["cancelled"] == 1 and not e.table.events
    fresh = Search(e.world, e.ev)
    fresh.ev = replace(fresh.ev)
    assert api.release(fresh)["cancelled"] == 1 and not fresh.table.events
    current = Search(e.world, e.ev)
    assert api.release(current)["added"] == 1


def test_reexport_declares_its_import_and_its_actual_member():
    library, _ = SOURCE.split("def work()", 1)
    cases = {
        "registration": library,
        "surface": "from registration import Child as View\n",
        "consumer": "from surface import View as Child\ndef work():return Child.table\n",
    }
    (row,) = api.Inventory(generated(cases)).offers()
    assert row.address.scope == "consumer.work"
    assert row.address.owner == "registration.Parent"
    assert row.address.target == "registration.Slot.__get__"
    assert "binding_alias" in {step.operation for step in row.event.proof.path}
    assert len(row.event.proof.path) <= api.Table.depth
    assert not api.catalog(generated({**cases, "surface": cases["surface"] + "View=foreign\n"}))


def test_plan_opt_in_is_typed():
    import pytest
    from pythonstan.tcb_core.options import FixpointPlan

    assert not FixpointPlan().contributed_descriptors
    with pytest.raises(ValueError):
        FixpointPlan(contributed_descriptors=True)
    with pytest.raises(ValueError):
        FixpointPlan(contributed_descriptors=1, positive_events=True, conditional_events=True)


PROGRAM = """class Slot:
    def __init__(self,manager):self.manager=manager
    def __get__(self,instance,owner):return self.manager
class Provider:
    def contribute_to_class(self,model,name):
        setattr(model,name,Slot(self))
class Service(Provider):pass
def create(cls):return cls()
class Root:
    records=create(Service)
class Leaf(Root):pass
Provider.contribute_to_class(Root.records,Root,'records')
def query():return Leaf.records
"""


def native(root, enabled, program=PROGRAM):
    from unittest.mock import patch

    from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
    from pythonstan.tcb_core.gates import witness_publication_v31 as pub
    from pythonstan.tcb_core.options import (
        EntryPointDiscoveryMode,
        FixpointPlan,
        PointerAnalysisOptions,
    )
    from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

    root.mkdir()
    (root / "entry.py").write_text(program)
    plan = FixpointPlan(
        positive_events=True,
        conditional_events=True,
        independent_stages=True,
        contributed_descriptors=enabled,
    )
    opts = PointerAnalysisOptions(
        fixpoint=plan, entry_point_discovery=EntryPointDiscoveryMode.MODULE_TOP_ONLY
    )
    observed = []
    release = api.release

    def snapshot(engine):
        s = engine.world.ctx.s
        t = engine.table
        return (
            s.settled_publication(),
            s._intern.atom_count(),
            s._intern.slot_count(),
            dict(s._vals),
            tuple(s._intern._ports),
            tuple(t.pending),
            frozenset(t.seen),
            t.stop,
            {k: tuple(v) for k, v in s._calls_by_stmt.items()},
            {
                k: (v.callee_closed, v.opaque_effect, bool(v.binding_errors))
                for k, v in s._call_evidence.items()
            },
            tuple(
                frozenset(getattr(s._frames, x))
                for x in ("scopes", "active", "supported", "routes", "clean", "external")
            ),
            {k: dict(v) for k, v in t.values.items()},
            {k: dict(v) for k, v in t.links.items()},
            {k: tuple(v) for k, v in t.watch.items()},
        )

    def watch(engine):
        before = snapshot(engine)
        events = dict(engine.table.events)
        counts = release(engine)
        assert before == snapshot(engine)
        assert all(engine.table.events[k] is evt for k, evt in events.items())
        extra = tuple(evt for k, evt in engine.table.events.items() if k not in events)
        assert all(
            not e.exact and e.receiver.ident is None and e.proof.anchor is None for e in extra
        )
        observed.append((engine, counts, extra))

    with patch.object(api, "release", watch):
        out = DemandDrivenOrchestrator().run_project(
            str(root),
            enable_local_refine=False,
            enable_smt=False,
            enable_backfill=False,
            pointer_opts=opts,
        )

    def edges(rows):
        return frozenset(
            (r.caller_scope, r.callee_qualname.replace(":", "."), r.provenance) for r in rows
        )

    raw = edges(out.pt_solver.call_edges())
    client = edges(CallGraphClient().extract_call_graph(out, current=True))
    published = pub.current(out.pt_solver)
    return observed, raw, client, published


def test_native_hook_is_opt_in_and_terminal(tmp_path):
    original, old_raw, old_client, _ = native(tmp_path / "off", False)
    assert not original
    recorded, raw, client, published = native(tmp_path / "on", True)
    ((engine, counts, extra),) = recorded
    assert counts["added"] == 1
    assert len(extra) == 1
    expected = {("entry.query", "entry.Slot.__get__", "HeuristicSeed")}
    assert raw - old_raw == client - old_client == expected
    assert old_raw <= raw and old_client <= client
    assert not api.release(engine)["added"]
    assert extra[0] in published.proof


def test_inactive_registration_does_not_create_a_descriptor_call(tmp_path):
    program = PROGRAM.replace("Provider.contribute_to_class(Root.records,Root,'records')", "")
    recorded, raw, client, _ = native(tmp_path / "dormant", True, program)
    ((_, counts, extra),) = recorded
    assert counts["missing_call"] == 1 and not extra
    assert not any(r[1] == "entry.Slot.__get__" for r in raw | client)
