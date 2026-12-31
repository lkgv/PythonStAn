"""A spare lexical receipt must stay speculative and respect every reservation."""

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm import routed_seed
from pythonstan.untrusted_llm.lexical_seed_v31 import LexicalTail, offers
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
from tests.soundness.test_open_seed_sets import run


SOURCE = """class Group(External):
    def dispatch(self, x):
        return self._push(x)
    def _push(self, x):
        return x
"""


def prepare(path, code=SOURCE):
    (path / "sample.py").write_text(code)
    return Lens(path)


def tail(lens, choices=(), limit=5, fallback=True):
    base = PlannedSeed(lens, choices, limit=limit, fallback=fallback, skip_unbound=True)
    return LexicalTail(base, lens)


@pytest.mark.parametrize("review", ("unreviewed", "abstain", "veto", "approved", "no spare", "off"))
def test_no_replacement_and_no_exact(tmp_path, review):
    lens = prepare(tmp_path)
    choice, = offers(lens, set())
    queue = {
        "abstain": [Selection(choice.call, ())],
        "veto": [Selection(choice.call, ("sample.Other.bad",))],
        "approved": [choice],
    }
    injector = tail(lens, queue.get(review, []), limit=int(review != "no spare"), fallback=review != "off")
    out = run(tmp_path, injector)
    expected = review in ("unreviewed", "approved")
    assert len(injector.received) == len(injector.decisions) == int(expected)
    assert out.activation_counters.open_seed_accepted == int(expected)
    if expected:
        slot, _, kind = injector.received[0]
        assert kind == "MethodProposal"
        assert injector.decisions[0][-1] == ("source" if review == "approved" else "lexical")
        v = out.pt_solver.get_slot_val(slot)
        assert v.v_heur and v.omega_open and not v.v_exact
        assert {e.provenance for e in out.pt_solver.call_edges()
                if e.caller_scope == "sample.Group.dispatch"} == {"HeuristicSeed"}


@pytest.mark.parametrize("old,new", [
    ("self._push(x)", "self._push()"),
    ("self._push(x)", "self._push(*x)"),
    ("self._push(x)", "x._push(x)"),
    ("return self", "self=x\n        return self"),
    ("def dispatch", "@classmethod\n    def dispatch"),
    ("return self", "import dep as self\n        return self"),
    ("return self", "from dep import self\n        return self"),
    ("return self", "def self(): pass\n        return self"),
    ("return self", "class self: pass\n        return self"),
    ("return self", "try: pass\n        except ValueError as self: pass\n        return self"),
    ("return self", "match x:\n            case [*self]: pass\n        return self"),
    ("return self", "match x:\n            case {**self}: pass\n        return self"),
    ("return self", "match x:\n            case self: pass\n        return self"),
    ("def _push", "def _push(self, x): pass\n    def _push"),
    ("def _push", "@staticmethod\n    def _push"),
    ("self._push", "getattr(self, '_push')"),
])
def test_refuse_unsafe_or_nonlexical_hints(tmp_path, old, new):
    lens = prepare(tmp_path, SOURCE.replace(old, new))
    assert not tail(lens).extra.plan


def test_free_slot_only_after_primary_backfill(tmp_path, monkeypatch):
    lens = prepare(tmp_path, SOURCE + "\ndef make(factory): return factory()\n")

    def ordered(index, ports, clues):
        for stmt, slot in routed_seed.anchors(ports, index._intern).items():
            scope, call = index._stmt_owner[stmt]
            if scope.qualname == "sample.make":
                yield routed_seed.Route(slot, stmt, scope.qualname, call.span.start_line,
                                        ("sample:Group",), 1)

    monkeypatch.setattr(routed_seed, "route_rows", ordered)
    injector = tail(lens, limit=1)
    run(tmp_path, injector)
    assert injector.received == injector.original.received
    assert len(injector.received) == 1
    assert injector.decisions[0][0] == "sample.make"
