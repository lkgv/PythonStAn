"""Signed synthetic fixtures for replayed, additive operator delegation."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import mkdtemp
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_operator_v31 as op, witness_publication_v31 as pub
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

BASE = """class Box:
    def __init__(self, value):
        self.item = value
    def reveal(self):
        return self.item
    def __add__(self, other):
        return self.reveal() + other
"""
ENTRY = """def act():
    return Box(2) + 3
act()
"""
PLAN = FixpointPlan(independent_stages=True, positive_events=True, operator_checks=32)


_sessions = {}


@pytest.fixture(autouse=True)
def clear_sessions():
    try:
        yield
    finally:
        _sessions.clear()


def refresh(out):
    pub.supplement(_sessions[id(out.pt_solver)])


def analyze(tmp_path, code=BASE + ENTRY, *, plan=PLAN, local=False, extra=None):
    folder = Path(mkdtemp(dir=tmp_path))
    (folder / "demo.py").write_text(code)
    if extra:
        (folder / "other.py").write_text(extra)
    options = PointerAnalysisOptions(fixpoint=plan, separate_decorator_returns=True)
    publish = pub.supplement
    def remember(session):
        _sessions[id(session.pt_solver)] = session
        publish(session)
    with patch.object(pub, "supplement", remember):
        session = DemandDrivenOrchestrator().run_project(
            str(folder), pointer_opts=options, enable_local_refine=local, enable_backfill=local, enable_smt=local,
            max_refinement_queries=32)
    assert session.pt_solver.settled_publication() and not session.pt_solver._budget_exhausted
    return session


def pairs(items):
    return {(*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line) for e in items if e.provenance == "Exact"}


def check(out):
    solver = out.pt_solver
    publication = pub.current(solver)
    assert publication is not None
    metrics = {k: v for k, v in publication.metrics if k.startswith("operator_")}
    events = [e for e in publication.proof if e.operation == "operator_delegation"]
    raw = pairs(solver.call_edges())
    client = pairs(CallGraphClient().extract_call_graph(out, current=True))
    for event in events:
        assert event.exact and event.proof.request is None
        assert event.receiver.ident in solver._slot(event.proof.anchor).v_exact
        assert solver._intern.get_atom(event.receiver.ident).alloc_stmt_id == event.proof.allocation
        assert event.proof.path[0].site == event.proof.allocation
        assert event.proof.path[-1].site == event.site
        assert event.proof.path[-2].operation == "forward_operator"
        host, target = solver._scopes[event.host], solver._scopes[event.target]
        st, = [s for s in host.stmts if s.stmt_id == event.site]
        assert isinstance(st, ir.IRCallStmt)
        assert (host.qualname, target.qualname, st.span.start_line) in raw & client
    assert len(events) == metrics.get("operator_emitted", 0)
    return events, metrics


@pytest.mark.parametrize("local", [False, True])
def test_literal(tmp_path, local):
    before = analyze(tmp_path, plan=replace(PLAN, operator_checks=0), local=local)
    out = analyze(tmp_path, local=local)
    events, metrics = check(out)
    assert len(events) == 1, str(metrics)
    assert metrics["operator_replays"] == metrics["operator_verified"] == 1
    added = pairs(out.pt_solver.call_edges()) - pairs(before.pt_solver.call_edges())
    assert added == {("demo.Box.__add__", "demo.Box.reveal", 7)}
    assert not (pairs(before.pt_solver.call_edges()) - pairs(out.pt_solver.call_edges()))
    assert before.pt_solver._vals == out.pt_solver._vals
    assert before.pt_solver._call_evidence == out.pt_solver._call_evidence

SIBLING = """    def __sub__(self, other):
        return self.reveal() - other
"""
UNARY = """    def __neg__(self):
        return -self.reveal()
"""
COMPARE = """    def __le__(self, other):
        return self.reveal() <= other
"""
INDIRECT = """    def __getattr__(self, key):
        return None
    def __setattr__(self, key, value):
        raise RuntimeError
    @property
    def __class__(self):
        return int
"""
SETUP = """    def __init__(self, value, cache=None, label=None):
        object.__setattr__(self, 'item', value)
        object.__setattr__(self, '_cache', cache or {})
        if label is not None:
            object.__setattr__(self, 'note', label)
"""
OWNER = BASE.replace("    def __init__(self, value):\n        self.item = value\n", SETUP)


def hosts(out):
    return {out.pt_solver._scopes[e.host].qualname.rsplit(".", 1)[1] for e in check(out)[0]}


@pytest.mark.parametrize("extra,expr,expect", [
    (SIBLING, "Box(7) - 1", "__sub__"),
    (UNARY, "-Box(10)", "__neg__"),
    (COMPARE, "Box(3) <= Box(4)", "__le__"),
    (COMPARE, "Box(3) <= 7", "__le__"),
    ("", "Box(value=2) + 5", "__add__"),
    ("", "Box(lambda: 10) + 1", "__add__"),
])
def test_forward_modes(tmp_path, extra, expr, expect):
    out = analyze(tmp_path, BASE + extra + ENTRY.replace("Box(2) + 3", expr))
    assert hosts(out) == {expect}, str(check(out)[1])


def test_ordinary_fallback_cannot_hide_real_method(tmp_path):
    out = analyze(tmp_path, OWNER + INDIRECT + ENTRY.replace("Box(2)", "Box(lambda: 2)"))
    assert hosts(out) == {"__add__"}, str(check(out)[1])


def test_imported_receiver(tmp_path):
    out = analyze(tmp_path, "from other import Box as Guest\n" + ENTRY.replace("Box(", "Guest("), extra=BASE)
    assert hosts(out) == {"__add__"}, str(check(out)[1])


POOLED = """def act():
    x = Box(1)
    x += 3
    x = Box(9)
    x -= 2
    return x
act()
"""


def test_distinct_fresh_operands(tmp_path):
    out = analyze(tmp_path, BASE + SIBLING + POOLED)
    events, counts = check(out)
    assert hosts(out) == {"__add__", "__sub__"}, str(counts)
    assert len({e.receiver.ident for e in events}) == len({e.proof.allocation for e in events}) == 2
    solver = out.pt_solver
    statements = {st.stmt_id: st for u in solver._scopes.values() for st in u.stmts}
    for event in events:
        entry = statements[event.proof.allocation]
        operation = statements[event.proof.path[-2].site]
        assert entry.span.start_line + 1 == operation.span.start_line
        assert "adjacent_copy" in {x.operation for x in event.proof.path}


def test_limit_and_opaque_routing(tmp_path):
    text = BASE + SIBLING + POOLED
    full = analyze(tmp_path, text)
    events, _ = check(full)
    ids_ = sorted(e.proof.path[-2].site for e in events)
    assert len(ids_) == 2
    for key in ids_:
        plan = replace(PLAN, operator_checks=1, operator_priority=(12345678, key))
        candidate = analyze(tmp_path, text, plan=plan)
        chosen, costs = check(candidate)
        assert len(chosen) == 1 and chosen[0].proof.path[-2].site == key
        assert costs["operator_menu"] == 2
        assert costs["operator_attempts"] == costs["operator_replays"] == costs["operator_remaining"] == 1
        # A tiny proof can take fewer than one kernel process-clock tick.
        assert costs["operator_total_ns"] >= costs["operator_verification_ns"] >= 0
        assert costs["operator_elapsed_ns"] > 0
        assert costs["operator_slot_reads"] and costs["operator_bind_checks"]
    reranked = analyze(tmp_path, text, plan=replace(PLAN, operator_priority=tuple(reversed(ids_))))
    assert hosts(reranked) == hosts(full)
    assert pairs(reranked.pt_solver.call_edges()) == pairs(full.pt_solver.call_edges())


@pytest.mark.parametrize("kwargs", [
    {"operator_checks": -1}, {"operator_checks": True}, {"operator_checks": 257},
    {"operator_priority": (1, 1)}, {"operator_priority": (1 << 63,)}, {"operator_priority": (-1,)},
    {"operator_priority": [1]}, {"operator_priority": (True,)}, {"operator_priority": ("1",)},
    {"operator_priority": tuple(range(4097))}, {"operator_checks": 0, "operator_priority": (1,)},
    {"split_provenance": False}, {"stage_one": False}, {"independent_stages": False}, {"positive_events": False},
])
def test_no_untrusted_payload(kwargs):
    with pytest.raises(ValueError):
        replace(PLAN, **kwargs)


@pytest.mark.parametrize("method", [
    "    def __getattribute__(self, name):\n        return None\n",
    "    def __new__(cls, *args):\n        return object.__new__(cls)\n",
    "    def __del__(self):\n        pass\n",
    "    def __add__(self, other):\n        return other\n",
    "    def reveal(self):\n        return 1\n",
    "    reveal = lambda self: 0\n",
    "    __slots__ = ('reveal',)\n",
])
def test_competing_declarations(tmp_path, method):
    assert not hosts(analyze(tmp_path, BASE + method + ENTRY))


@pytest.mark.parametrize("left,right", [
    ("class Box:", "class Box(object):"),
    ("class Box:", "class Box(metaclass=type):"),
    ("class Box:", "def deco(x): return x\n@deco\nclass Box:"),
    ("    def reveal", "    @property\n    def reveal"),
    ("    def reveal", "    @staticmethod\n    def reveal"),
    ("    def reveal", "    @classmethod\n    def reveal"),
    ("    def __add__", "    @staticmethod\n    def __add__"),
    ("    def reveal", "    async def reveal"),
    ("return self.item", "yield self.item"),
    ("reveal(self)", "reveal(self, needed)"),
    ("__add__(self, other)", "__add__(self, other, required)"),
    ("self.reveal()", "self.reveal(0)"),
    ("self.reveal()", "self.absent()"),
    ("self.item = value", "self.reveal = value"),
    ("self.item = value", "self.__class__ = value"),
    ("self.item = value", "self.item = self"),
    ("self.item = value", "setattr(self, 'reveal', value)"),
    ("self.item = value", "object.__setattr__(self, 'reveal', value)"),
    ("self.item = value", "object.__setattr__(self, value, value)"),
    ("self.item = value", "self.__dict__['reveal'] = value"),
    ("self.item = value", "publish(self)"),
    ("self.item = value", "return 1"),
    ("return self.reveal() + other", "return other + self.reveal()"),
    ("return self.reveal() + other", "if other: return self.reveal()"),
    ("return self.reveal() + other", "self = other\n        return self.reveal()"),
    ("return self.reveal() + other", "return unrelated(self).reveal()"),
    ("Box(2) + 3", "3 + Box(2)"),
    ("Box(2) + 3", "Box(2) + unresolved"),
    ("Box(2) + 3", "Box(2) + factory()"),
    ("Box(2) + 3", "Box(2) + Nested(2)"),
    ("Box(2) + 3", "Box(mutate()) + 3"),
    ("Box(2) + 3", "Box(*values) + 3"),
    ("Box(2) + 3", "Box(2, 3) + 3"),
    ("Box(2) + 3", "Box() + 3"),
    ("Box(2) + 3", "Box(2) + Box(mutate())"),
    ("Box(2) + 3", "Box(2) + Box(2).reveal()"),
])
def test_negative_surfaces(tmp_path, left, right):
    src = BASE + "class Nested(Box):\n    pass\n" + ENTRY
    assert left in src
    assert not hosts(analyze(tmp_path, src.replace(left, right)))


@pytest.mark.parametrize("pre", [
    "Box.reveal = lambda self: 0",
    "Box.__add__ = lambda self, x: x",
    "del Box.reveal",
    "setattr(Box, 'reveal', 10)",
    "type.__setattr__(Box, 'reveal', f)",
    "target = Box\nsetattr(target, name, f)",
    "target = Box\ndelattr(target, 'reveal')",
    "target = Box\ntarget.reveal = f",
    "Box.reveal.__code__ = f.__code__",
    "exec('Box.reveal = f')",
    "globals()['Box'] = other",
])
def test_mutation(tmp_path, pre):
    assert not hosts(analyze(tmp_path, BASE + pre + "\n" + ENTRY))


def test_no_intervening_alias(tmp_path):
    prefix = "def act():\n    x = Box(1)\n"
    tail = "    x += 2\n    return x\nact()\n"
    for branch in ("    x.reveal = value\n", "    saved = x\n", "    publish(x)\n"):
        assert not hosts(analyze(tmp_path, BASE + prefix + branch + tail))
    extra = "    def __iadd__(self, value):\n        return self\n"
    assert not hosts(analyze(tmp_path, BASE + extra + prefix + tail))


def test_primitives_and_setter(tmp_path):
    assert not hosts(analyze(tmp_path, BASE + INDIRECT + ENTRY))
    assert not hosts(analyze(tmp_path, "object = custom\n" + OWNER + ENTRY))
    assert not hosts(analyze(tmp_path, OWNER.replace("'item'", "'__dict__'") + ENTRY))


def test_ambiguity_with_no_fresh_introduction(tmp_path):
    src = BASE + "def act(x):\n    return x + 3\n"
    out = analyze(tmp_path, src, plan=replace(PLAN, operator_priority=(11, 15, 22)))
    assert not hosts(out)


@pytest.mark.parametrize("kind", [
    "allocation", "operator", "helper", "class", "method", "receiver", "value", "load", "constructor_arg",
])
def test_mixed_retracts_and_cannot_republish(tmp_path, kind):
    out = analyze(tmp_path)
    solver = out.pt_solver
    event, = check(out)[0]
    index = solver._intern
    steps = {x.operation: x.site for x in event.proof.path}
    site = steps["forward_operator"]
    calls = {x.stmt_id: x for x in solver._dynamic if x.kind.name == "CALL"}
    owner = solver._scopes[event.host].parent_scope_id
    home = solver._scopes[owner].parent_scope_id
    node, = [st for st in solver._scopes[event.host].stmts if st.stmt_id == event.site]
    cells = {
        "allocation": event.proof.anchor,
        "class": index._slot_map[ids.make_var_slot_desc(home, "Box")],
        "method": index._slot_map[ids.make_var_slot_desc(owner, "reveal")],
        "operator": calls[site].src_slot, "helper": calls[event.site].src_slot,
        "receiver": index._slot_map[ids.SlotDescriptor(ids.SlotKind.PARAM, event.host, "self")],
        "value": calls[site].pos_arg_slots[0][0],
        "load": index._slot_map[ids.make_var_slot_desc(event.host, node.func_var)],
        "constructor_arg": calls[event.proof.allocation].pos_arg_slots[0][0],
    }
    old = pub.current(solver)
    bad = index.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "foreign.Guess"))
    solver.add_base_fact(cells[kind], Value(v_heur=Value.from_exact_atom(bad).v_exact))
    assert pub.current(solver) is None
    solver.solve_to_fixpoint()
    assert solver.settled_publication() and pub.current(solver) is None
    assert ("demo.Box.__add__", "demo.Box.reveal", 7) not in pairs(solver.call_edges())
    refresh(out)
    assert pub.current(solver) is not old
    assert not check(out)[0]


def test_synthetic_call_split_frames_and_versions(tmp_path):
    out = analyze(tmp_path)
    solver = out.pt_solver
    event, = check(out)[0]
    sites = {step.site for step in event.proof.path}
    for i, call in enumerate(solver._dynamic):
        if call.kind.name != "CALL" or call.stmt_id not in sites:
            continue
        for bad in (replace(call, synthetic_entry=True), replace(call, provenance_bit=1),
                    replace(call, src_slot=None), replace(call, anchor_slot=9001),
                    replace(call, pos_arg_slots=call.pos_arg_slots + ((call.src_slot, False),))):
            solver._dynamic[i] = bad
            try:
                refresh(out)
                assert not check(out)[0]
            finally:
                solver._dynamic[i] = call
        solver._suspended_coarse_edges[call.src_slot] = ()
        try:
            refresh(out)
            assert not check(out)[0]
        finally:
            solver._suspended_coarse_edges.pop(call.src_slot)
        original = solver._frames.external
        solver._frames.external = original | {call.scope_id}
        try:
            refresh(out)
            assert not check(out)[0]
        finally:
            solver._frames.external = original
        solver._frames.scopes.add(call.scope_id)
        try:
            refresh(out)
            assert not check(out)[0]
        finally:
            solver._frames.scopes.remove(call.scope_id)
    refresh(out)
    assert hosts(out) == {"__add__"}


def test_replay_never_trusts_selected_class_or_missing_identity(tmp_path):
    out = analyze(tmp_path)
    solver = out.pt_solver
    event, = check(out)[0]
    cls = solver._constructed_instances.pop(event.receiver.ident)
    try:
        refresh(out)
        assert not check(out)[0]
    finally:
        solver._constructed_instances[event.receiver.ident] = cls
    old_verify = op.Check.verify
    checked = []
    def inconsistent(self, candidate):
        found = old_verify(self, candidate)
        checked.append(found)
        return found if len(checked) == 1 else replace(found, site=found.site + 1)
    with patch.object(op.Check, "verify", inconsistent):
        refresh(out)
        assert len(checked) == 2
        assert not check(out)[0]
    refresh(out)
    assert hosts(out) == {"__add__"}

DESCRIPTOR = """def metadata(label, primitive, literal):
    def __new__(cls, method):
        value = primitive.__new__(cls, literal)
        value.fn = method
        return value
    def __get__(self, obj, owner=None):
        if obj is None:
            return self
        return self.fn(obj)
    return type(label, (primitive,), {'__new__': __new__, '__get__': __get__})

"""
VIEW = """    @metadata('entry', str, __name__)
    def label(self):
        return 'display'
    alias = reveal
"""
META = DESCRIPTOR + BASE + VIEW + ENTRY


def test_physical_metadata_decorator(tmp_path):
    out = analyze(tmp_path, META)
    assert hosts(out) == {"__add__"}, str(check(out)[1])


def test_outer_call_in_a_speculative_only_body_cannot_authorize_dispatch(tmp_path):
    out = analyze(tmp_path, BASE.replace("self.reveal() + other", "self.reveal().combine(other)") + ENTRY)
    assert not hosts(out)
    assert check(out)[1].get("operator_reject_polluted") == 1


@pytest.mark.parametrize("before,after", [
    ("primitive.__new__", "foreign"),
    ("value.fn = method", "mutate(value)"),
    ("'__get__': __get__", "'__set_name__': __get__"),
    ("return type(", "return factory("),
    ("    alias = reveal", "    alias = foreign"),
    ("    alias = reveal", "    alias = reveal\n    alias = other"),
    ("    @metadata", "    str = foreign\n    @metadata"),
    ("    @metadata", "    @foreign"),
    (", str, __name__", ", unavailable, __name__"),
    ("def __get__(self, obj, owner=None)", "def __get__(self, obj, owner=mutate())"),
    ("def metadata(", "type=unknown\ndef metadata("),
    ("def metadata(", "import builtins as b\nb.type = unknown\ndef metadata("),
    ("def metadata(", "import builtins\nsetattr(builtins,'type',unknown)\ndef metadata("),
])
def test_metadata_adversaries(tmp_path, before, after):
    assert before in META
    assert not hosts(analyze(tmp_path, META.replace(before, after)))


def test_recursive_implicit_entry_does_not_authorize_itself(tmp_path):
    src = BASE.replace("self.reveal() + other", "self.reveal().__add__(other)") + ENTRY
    out = analyze(tmp_path, src)
    assert not hosts(out)
    assert check(out)[1].get("operator_reject_polluted") == 1


@pytest.mark.parametrize("slots", [
    "()", "('wrong',)", "('__weakref__',)", "('item', 'item')",
    "('__item', '_Box__item')", "('not a name',)", "('item',)\n    __slots__ = ()",
])
def test_constructor_must_have_real_storage(tmp_path, slots):
    code = BASE.replace("class Box:", "class Box:\n    __slots__ = " + slots) + ENTRY
    out = analyze(tmp_path, code)
    assert not hosts(out)
    if slots == "()":
        assert check(out)[1].get("operator_reject_init_storage") == 1


@pytest.mark.parametrize("slots", ["('item',)", "('__dict__',)", "('other', '__dict__')"])
def test_constructor_storage_positive(tmp_path, slots):
    code = BASE.replace("class Box:", "class Box:\n    __slots__ = " + slots) + ENTRY
    out = analyze(tmp_path, code)
    assert hosts(out) == {"__add__"}, str(check(out)[1])


def test_private_storage_and_literal_setattr_are_different(tmp_path):
    code = BASE.replace("class Box:", "class Box:\n    __slots__ = ('__item',)") + ENTRY
    code = code.replace("self.item", "self.__item")
    out = analyze(tmp_path, code)
    assert hosts(out) == {"__add__"}, str(check(out)[1])
    # The ordinary single-write shape has no independent live init frame.
    # A literal setattr never gives permission to activate that body.
    for key in ("__item", "_Box__item"):
        explicit = code.replace("self.__item = value", f"object.__setattr__(self, '{key}', value)")
        out = analyze(tmp_path, explicit)
        assert not hosts(out)
        assert check(out)[1].get("operator_reject_frame") == 1


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("argument", ["2", "lambda:2"])
def test_verified_setattr_must_use_actual_slot_spelling(tmp_path, fallback, argument):
    owner = OWNER.replace("class Box:", "class Box:\n    __slots__ = ('__item', '_cache')")
    owner = owner.replace("self.item", "self.__item")
    context = (INDIRECT if fallback else "") + ENTRY.replace("Box(2)", f"Box({argument})")
    absent = analyze(tmp_path, owner.replace("'item'", "'__item'") + context)
    assert not hosts(absent)
    assert check(absent)[1].get("operator_reject_init_storage") == 1
    present = analyze(tmp_path, owner.replace("'item'", "'_Box__item'") + context)
    assert hosts(present) == {"__add__"}, str(check(present)[1])


@pytest.mark.parametrize("mutation", [
    "alias = locals()\nalias['Box'] = foreign",
    "ns = globals()\nns.update({'Box':foreign})",
    "ns = vars()\nns['Box'] = foreign",
    "getattr(type, '__setattr__')(Box, 'reveal', foreign)",
    "set_field = getattr(type, '__setattr__')\nset_field(Box, 'reveal', foreign)",
    "select = getattr\nselect(type, '__setattr__')(Box, 'reveal', foreign)",
    "getattr(Box, '__setattr__')(Box, 'reveal', foreign)",
    "def mutate():\n    global Box\n    Box = foreign\nmutate()",
    "fn = setattr\nfn(Box, 'reveal', foreign)",
    "bag = [Box]\nsetattr(bag[0], 'reveal', foreign)",
    "alias = Box\nsecond = alias\nsetattr(second, 'reveal', foreign)",
])
def test_namespace_indirection(tmp_path, mutation):
    assert not hosts(analyze(tmp_path, BASE + mutation + "\n" + ENTRY))
