"""Synthetic-only G tests. No runtime traces, project inputs or model calls."""

from __future__ import annotations

import ast
from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.gates import witness_family_v31 as family, witness_search_v31 as search
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

BASE = """class Root:
    def work(self, value):
        return value

    def forward(self, value):
        return self.work(value)

class Child(Root):
    def work(self, value):
        return value

class Grand(Child): pass

class Wrong(Root):
    def work(self): return 0

class Different:
    def work(self, value): return value
"""
DIAMOND = """class Base:
    def work(self, value): return value

class Left(Base):
    def forward(self, value):
        return super().work(value)

class Right(Base):
    def work(self, value): return value

class Both(Left, Right): pass
"""
PACK = """class Base:
    def __init__(self, a, *, tone): self.a = a

class Child(Base):
    def __init__(self, *args, **options):
        super().__init__(*args, **options)
"""
STUB = """class Root:
    def work(self, value): return value
    def forward(self, value): return self.work(value)
"""


def position(src, name="work"):
    node = next(
        n
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == name
    )
    return node.lineno, node.col_offset, node.end_lineno, node.end_col_offset


def key(src=BASE, scope="Root.forward", label="work"):
    return ("sample." + scope, position(src, label))


def _run_project(path, source, choices, *, closed=False, allow=None):
    before = search.Search.run
    saved = {}

    def hook(engine, qs, **kwargs):
        t = before(engine, qs, **kwargs)
        prev = dict(t.events)
        saved["engine"] = engine
        menu = {
            s.key: (s, c) for s, c in family.Domain(engine.world, engine.ev, allow=allow).visit()
        }
        saved["menus"] = menu
        if closed:
            engine.ev = replace(
                engine.ev, closed=frozenset(s.call.stmt_id for s, c in menu.values())
            )
        snapshot = (len(t.values), len(t.links), len(t.pending), len(t.seen), len(t.watch))
        saved["metrics"] = family.release(engine, choices, allow=allow)
        assert snapshot == (len(t.values), len(t.links), len(t.pending), len(t.seen), len(t.watch))
        saved["extra"] = [v for k, v in t.events.items() if k not in prev]
        assert all(t.events[k] is v for k, v in prev.items())
        return t

    # Standalone run, with all menu admission before the witness publication.
    with patch.object(search.Search, "run", hook):
        options = PointerAnalysisOptions(
            fixpoint=FixpointPlan(independent_stages=True, positive_events=True),
            separate_decorator_returns=True,
        )
        (path / "sample.py").write_text(source)
        out = DemandDrivenOrchestrator().run_project(
            str(path), pointer_opts=options, enable_local_refine=False
        )
        assert out.pt_solver.settled_publication() and not out.pt_solver._budget_exhausted
    return out, saved


def graph(out):
    s = out.pt_solver

    def pairs(values):
        return {
            (*canonical_call_pair(x.caller_scope, x.callee_qualname), x.provenance) for x in values
        }

    return pairs(s.call_edges()), pairs(CallGraphClient().extract_call_graph(out, current=True))


def selected_facts(data):
    return {(x.cls, x.member.scope.qualname, x.aliases) for x in data[1]}


def test_conditional_class_only(tmp_path):
    k = key()
    before, _ = _run_project(tmp_path, BASE, {})
    existed = graph(before)
    out, data = _run_project(tmp_path, BASE, {k: ("sample.Child",)})
    assert selected_facts(data["menus"][k]) == {
        ("sample.Root", "sample.Root.work", 0),
        ("sample.Child", "sample.Child.work", 1),
    }
    assert data["metrics"]["emitted"] == 1
    (record,) = data["extra"]
    assert not record.exact and record.proof.request is not None
    assert record.proof.anchor is None and record.receiver.ident is None
    assert record.proof.allocation is None
    assert record.receiver.cls == "sample.Child"
    assert record.operation == "family_self"
    s = out.pt_solver
    assert s._vals == before.pt_solver._vals
    assert s._frames.stats() == before.pt_solver._frames.stats()
    assert s._call_evidence == before.pt_solver._call_evidence
    now = graph(out)
    edge = ("sample.Root.forward", "sample.Child.work", "HeuristicSeed")
    for old, new in zip(existed, now, strict=True):
        assert edge in new and new - old == {edge}
        assert old.issubset(new)
    witness = s.contracts.call_witnesses
    s._rederive(())
    assert not s._settled_property_calls()
    s.solve_to_fixpoint()
    assert s.settled_publication() is not witness.revision
    assert not any(
        e.caller_scope == edge[0] and e.callee_qualname == edge[1] for e in s.call_edges()
    )


def test_preserve_existing_exact(tmp_path):
    out, data = _run_project(tmp_path, BASE, {key(): ("sample.Child", "sample.Root")})
    assert data["metrics"]["emitted"] == data["metrics"]["covered"] == 1
    for edges in graph(out):
        assert ("sample.Root.forward", "sample.Root.work", "Exact") in edges
        assert ("sample.Root.forward", "sample.Root.work", "HeuristicSeed") not in edges
        assert ("sample.Root.forward", "sample.Child.work", "HeuristicSeed") in edges


def test_two_distinct_choices(tmp_path):
    src = BASE + "\nclass Second(Root):\n    def work(self,value): return value\n"
    out, data = _run_project(tmp_path, src, {key(src): ("sample.Child", "sample.Second")})
    assert data["metrics"]["emitted"] == 2
    assert {r.receiver.cls for r in data["extra"]} == {"sample.Child", "sample.Second"}
    assert all(not r.exact for r in data["extra"])
    s = out.pt_solver
    assert len({s._scopes[e.target].qualname for e in data["extra"]}) == 2


@pytest.mark.parametrize(
    "arg",
    [
        (),
        ("sample.Wrong",),
        ("sample.Different",),
        ("sample.Grand",),
        ("sample.NotFound",),
        ("sample.Child", "sample.Different"),
        ("sample.Child", "sample.Child"),
        ("sample.Child.work",),
        ("sample.Child();",),
        (True,),
        (" sample.Child",),
        "sample.Child",
        ["sample.Child"],
    ],
)
def test_refuse_outside_menu(tmp_path, arg):
    _, data = _run_project(tmp_path, BASE, {key(): arg})
    assert not data["extra"]


def test_closed_call_refuses_every_direction(tmp_path):
    _, data = _run_project(tmp_path, BASE, {key(): ("sample.Child", "sample.Root")}, closed=True)
    assert not data["extra"]


@pytest.mark.parametrize(
    "badkey",
    [
        ("sample.Root.forward", (0, 0, 0, 0)),
        ("sample.Root.forward", (1, 0, 1, -1)),
        ("sample.Root.forward", (1, 0, 1, 1)),
        ("sample.Other.forward", (6, 15, 6, 31)),
        ("sample.Root.forward", (True, 15, 6, 31)),
        ("src.sample.Root.forward", (6, 15, 6, 31)),
        1,
        None,
        "sample.Root.forward",
    ],
)
def test_bad_site(tmp_path, badkey):
    _, data = _run_project(tmp_path, BASE, {badkey: ("sample.Child",)})
    assert not data["extra"]


def test_diamond_after_lexical_owner(tmp_path):
    k = key(DIAMOND, "Left.forward")
    out, data = _run_project(tmp_path, DIAMOND, {k: ("sample.Both",)})
    assert selected_facts(data["menus"][k]) == {
        ("sample.Left", "sample.Base.work", 0),
        ("sample.Both", "sample.Right.work", 0),
    }
    (record,) = data["extra"]
    assert out.pt_solver._scopes[record.target].qualname == "sample.Right.work"
    assert record.operation == "family_super" and not record.exact


def test_unpacked_conditional_only(tmp_path):
    k = key(PACK, "Child.__init__", "__init__")
    _, data = _run_project(tmp_path, PACK, {k: ("sample.Child",)})
    (record,) = data["extra"]
    assert not record.exact and record.proof.anchor is None
    assert data["metrics"]["forwarded"] == 1


def test_override_ownership(tmp_path):
    src = BASE.replace(
        "class Child(Root):", "class Child(Root):\n    def forward(self,value): return 0"
    )
    _, data = _run_project(tmp_path, src, {key(src): ("sample.Child",)})
    assert not data["extra"]


def test_untrusted_owner_rebinding(tmp_path):
    src = BASE.replace("return self.work(value)", "self = Child()\n        return self.work(value)")
    _, data = _run_project(tmp_path, src, {key(src): ("sample.Child",)})
    assert not data["extra"]


def test_lexical_another_class_has_no_authority(tmp_path):
    _, data = _run_project(
        tmp_path, BASE, {key(): ("sample.Child",)}, allow=lambda q: q != "sample.Child"
    )
    assert not data["extra"]


def test_source_and_revision_lifetime(tmp_path):
    out, _ = _run_project(tmp_path, BASE, {key(): ("sample.Child",)})
    (tmp_path / "sample.py").write_text(BASE.replace("work", "step"))
    with pytest.raises(TCBInvariantViolationError):
        graph(out)


@pytest.mark.parametrize(
    "intro",
    [
        'options["tone"] = "low"',
        'options.setdefault("tone", "high")',
        'options.get("tone")',
        'unused=options["tone"]',
    ],
)
def test_forwarded_literal_shapes(tmp_path, intro):
    src = PACK.replace("        super()", f"        {intro}\n        super()")
    k = key(src, "Child.__init__", "__init__")
    _, data = _run_project(tmp_path, src, {k: ("sample.Child",)})
    assert (
        data["metrics"]["source_binder_attempts"] == data["metrics"]["target_binder_attempts"] == 1
    )
    (entry,) = data["extra"]
    assert entry.proof.anchor is entry.receiver.ident is None and not entry.exact


@pytest.mark.parametrize(
    "intro",
    [
        'options["wrong"] = "low"',
        'options.setdefault("wrong", "high")',
        'options.pop("tone", None)',
        "options.clear()",
        "options.update(new)",
        "alias = options",
        "mutator(options)",
        "mutator(*args)",
        'options[name] = "x"',
        'del options["tone"]',
        'options = {"tone":"high"}',
        "args = (1,)",
        'if flag: options["impossible"] = 1',
    ],
)
def test_refuse_escaped_or_mutated_forwarding(tmp_path, intro):
    src = PACK.replace("        super()", f"        {intro}\n        super()")
    k = key(src, "Child.__init__", "__init__")
    _, data = _run_project(tmp_path, src, {k: ("sample.Child",)})
    assert not data["extra"]


def test_reject_duplicate_keyword_from_literal_map(tmp_path):
    src = PACK.replace("        super()", '        options["tone"]=1\n        super()').replace(
        ".__init__(*args, **options)", ".__init__(*args, tone=2, **options)"
    )
    _, data = _run_project(
        tmp_path, src, {key(src, "Child.__init__", "__init__"): ("sample.Child",)}
    )
    assert not data["extra"]


def test_reject_consumed_keyword(tmp_path):
    src = PACK.replace("self, *args, **options", "self, *args, tone, **options")
    _, data = _run_project(
        tmp_path, src, {key(src, "Child.__init__", "__init__"): ("sample.Child",)}
    )
    assert not data["extra"]


def test_shadowed_super_refused(tmp_path):
    src = "def super(): pass\n\n" + DIAMOND
    _, data = _run_project(tmp_path, src, {key(src, "Left.forward"): ("sample.Both",)})
    assert not data["extra"]


@pytest.mark.parametrize(
    "intro",
    [
        "if flag: options['tone'] = 'a'",
        "if flag: options.setdefault('tone','b')",
        "if flag: options['tone'] = 'a'\n        else: options['tone']='b'",
        "if outer:\n            if inner: options['tone'] = 'a'",
    ],
)
def test_optional_literal_writes_bind_both_endpoints(tmp_path, intro):
    src = PACK.replace("        super()", f"        {intro}\n        super()")
    k = key(src, "Child.__init__", "__init__")
    _, data = _run_project(tmp_path, src, {k: ("sample.Child",)})
    assert data["metrics"]["keyword_intervals"] == 1
    assert data["metrics"]["target_binder_attempts"] == 2
    (record,) = data["extra"]
    assert not record.exact and record.proof.anchor is None


@pytest.mark.parametrize(
    "intro",
    [
        "if flag:\n            ",
        "while flag:\n            ",
        "if flag:\n            if ready:\n                ",
        "return ",
    ],
)
def test_read_only_pack_in_nested_call(tmp_path, intro):
    src = PACK.replace("        super()", f"        {intro}super()")
    k = key(src, "Child.__init__", "__init__")
    _, data = _run_project(tmp_path, src, {k: ("sample.Child",)})
    (record,) = data["extra"]
    assert not record.exact


def test_forwarding_to_another_call_does_not_mutate_private_mapping(tmp_path):
    src = PACK.replace("        super()", "        previous(**options)\n        super()")
    _, data = _run_project(
        tmp_path, src, {key(src, "Child.__init__", "__init__"): ("sample.Child",)}
    )
    assert data["metrics"]["emitted"] == 1


def test_guarded_added_key_cannot_conflict_with_explicit_name(tmp_path):
    src = PACK.replace(
        "        super()", '        if flag: options["tone"]=1\n        super()'
    ).replace(".__init__(*args, **options)", ".__init__(*args, tone=2, **options)")
    _, data = _run_project(
        tmp_path, src, {key(src, "Child.__init__", "__init__"): ("sample.Child",)}
    )
    assert not data["extra"]


def test_unbound_mro_alias_not_lexical_owner(tmp_path):
    src = DIAMOND.replace("forward(self, value)", "forward(self, value, Left)").replace(
        "super()", "super(Left,self)"
    )
    _, data = _run_project(tmp_path, src, {key(src, "Left.forward"): ("sample.Both",)})
    assert not data["extra"]


def test_explicit_super_is_supported_when_lexical(tmp_path):
    src = DIAMOND.replace("super()", "super(Left,self)")
    _, data = _run_project(tmp_path, src, {key(src, "Left.forward"): ("sample.Both",)})
    (entry,) = data["extra"]
    assert entry.operation == "family_super"
    assert entry.proof.anchor is None and not entry.exact


def test_wildcard_may_shadow_implicit_super(tmp_path):
    src = "from builtins import *\n" + DIAMOND
    _, data = _run_project(tmp_path, src, {key(src, "Left.forward"): ("sample.Both",)})
    assert not data["extra"]
