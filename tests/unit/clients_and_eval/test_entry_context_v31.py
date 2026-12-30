from dataclasses import replace

import pytest
from scripts.v31.replay_binding import analyze

from pythonstan.clients_and_eval.entry_context_v31 import _combine, _pure, entry_contexts
from pythonstan.tcb_core.errors import TCBInvariantViolationError
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as V, lattice_leq
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

SOURCE = """from plugin import read

def echo(arg):
    return arg

def start():
    one = echo(4)
    two = echo(arg="branch")
    other = echo(read())
    return one, two, other

def outer(x):
    return echo(x)
"""


def run(tmp_path, source=SOURCE):
    (tmp_path / "tiny.py").write_text(source)
    return DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)


def test_closed_view_is_one_join_across_both_known_callers(tmp_path):
    out = run(tmp_path)
    solver = out.pt_solver
    slots = tuple(solver.get_slot_val(n) for n in range(out.intern.slot_count()))
    before = solver.settled_publication()
    (view,) = entry_contexts(out)
    assert view.body == "tiny.echo" and view.incomplete_callers
    assert len(view.closed_sites) == len(view.other_sites) == 2
    coarse = dict(view.baseline)["arg"]
    pure = dict(view.pure)["arg"]
    assert coarse.omega_open and _pure(pure)
    assert {out.intern.get_atom(i).const_val for i in pure.v_exact} == {4, "branch"}
    assert lattice_leq(pure, coarse, out.intern)
    for site in view.closed_sites:
        assert view.inputs(site.caller, site.statement) == (view.pure, False)
        assert view.inputs("elsewhere", site.statement) == (view.baseline, True)
    for site in view.other_sites:
        assert view.inputs(site.caller, site.statement) == (view.baseline, True)
    assert view.inputs("tiny.start", -1) == (view.baseline, True)
    assert solver.settled_publication() is before
    assert (view,) == entry_contexts(out)
    assert slots == tuple(solver.get_slot_val(n) for n in range(out.intern.slot_count()))


def test_empty_open_and_redundant_hints_never_enter_pure():
    exact = V.from_exact_atom(ids.TRUE_ATOM_ID)
    hinted = V(v_heur=exact.v_exact)
    values = [
        V.bottom(),
        hinted,
        V.from_open_port(ids.PortId(1)),
        replace(exact, v_heur=hinted.v_heur),
        replace(exact, omega_open=hinted.v_heur),
    ]
    assert _pure(exact)
    for value in values:
        assert not _pure(value)
        with pytest.raises(ValueError):
            _combine([value, exact])


def test_no_heuristic_method_promotion(tmp_path):
    _, out, _, _ = analyze(tmp_path, "coarse")
    (view,) = entry_contexts(out)
    assert view.body == "example.Writer.send"
    assert not view.closed_sites and not view.pure
    assert view.other_sites[0].reason == "dispatch"
    assert any(v.omega_open for _, v in view.baseline)


def test_binding_and_frame_fail_closed(tmp_path):
    out = run(
        tmp_path,
        """def echo(arg=0):
    return arg

def many(*xs):
    return xs

def invoke(trigger, args):
    v = 5
    if trigger:
        v = args
    echo(v)
    echo(*args)
    echo()
    many(8)
    echo(2)
""",
    )
    (view,) = entry_contexts(out)
    assert view.body == "tiny.echo"
    assert len(view.closed_sites) == 1
    assert len(view.other_sites) >= 2
    assert {out.intern.get_atom(i).const_val for i in dict(view.pure)["arg"].v_exact} == {2}


def test_edited_source_cannot_reuse_proof(tmp_path):
    out = run(tmp_path)
    assert entry_contexts(out)
    (tmp_path / "tiny.py").write_text(SOURCE.replace("echo(4)", "echo(read())"))
    with pytest.raises(TCBInvariantViolationError, match="SOURCE_SNAPSHOT_CHANGED"):
        entry_contexts(out)


def test_no_snapshot_or_truncated_global_is_never_specialized(tmp_path, monkeypatch):
    out = run(tmp_path)
    with pytest.raises(TCBInvariantViolationError):
        entry_contexts(replace(out, _publication=None))
    monkeypatch.setattr(out.pt_solver, "_budget_exhausted", True)
    with pytest.raises(TCBInvariantViolationError, match="Settle the points-to solver"):
        entry_contexts(out)
