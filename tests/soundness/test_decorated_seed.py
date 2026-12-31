"""An admitted decorated symbol can only add a verified possible heuristic call."""
from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.tcb_core.protocols import VerifiedSeedReceipt

SOURCE = """codes = {}
def catalog(group):
    def store(f):
        codes[group + f.__name__] = f
        return f
    return store

@catalog('audio.')
def echo(sample):
    return sample

@catalog('audio.')
def monitor(sample):
    return sample

def play(action):
    return action(20)
"""


class Offer:
    def __init__(self, name, twice):
        self.name = name
        self.twice = twice
        self.slot = None

    def propose_verified_seeds(self, ports, symbols, intern, norm):
        units = map(symbols.get_scope_unit, symbols.scope_ids_in_project())
        host, = [u for u in units if u.qualname == "studio.play"]
        call, = [st for st in host.stmts if isinstance(st, ir.IRCallStmt)]
        key = ids.make_call_target_slot_desc(call.stmt_id)
        self.slot, = {k for k, *_ in ports if intern.get_slot(k) == key}
        atom = symbols.resolve_qualname("studio." + self.name)
        assert atom is not None
        receipt = VerifiedSeedReceipt(True, self.slot, atom, Value.from_exact_atom(atom))
        return (receipt,) * (2 if self.twice else 1)


def trial(path, src=SOURCE, name="echo", enabled=True, local=False, twice=False):
    (path / "studio.py").write_text(src)
    sender = Offer(name, twice)
    out = DemandDrivenOrchestrator().run_project(
        str(path), enable_local_refine=local, enable_smt=local, enable_backfill=local,
        pointer_opts=PointerAnalysisOptions(fixpoint=FixpointPlan(decorated_seeds=enabled)),
        seed_injector=sender,
    )
    s = out.pt_solver
    assert sender.slot is not None and s.settled_publication()
    raw = s.call_edges()
    client = CallGraphClient().extract_call_graph(out, current=True)
    pairs = [{(v, e.provenance) for e in rows
              for u, v in (canonical_call_pair(e.caller_scope, e.callee_qualname),) if u == "studio.play"}
             for rows in (raw, client)]
    return out, sender.slot, pairs


@pytest.mark.parametrize("name", ("echo", "monitor"))
@pytest.mark.parametrize("local", (False, True))
def test_only_nominated_symbol_can_activate(tmp_path, name, local):
    out, slot, pairs = trial(tmp_path, name=name, local=local)
    qualified = "studio." + name
    assert pairs == [{(qualified, "HeuristicSeed")}] * 2
    s = out.pt_solver
    assert s.contracts.counters["decorated_proposals"] == 1
    value = s.get_slot_val(slot)
    assert value.omega_open and not value.v_exact
    only, = value.v_heur
    assert out.intern.get_atom(only) == ids.AtomDescriptor(ids.AtomKind.FUNCTION, qualified)
    ordinary = out.sym_index.resolve_qualname(qualified)
    assert out.intern.get_atom(ordinary).kind is ids.AtomKind.INSTANCE
    assert not list(s.contracts.supported_edges(s))


@pytest.mark.parametrize("args", [
    dict(enabled=False),
    dict(twice=True),
    dict(src=SOURCE.replace("return f", "return alternate")),
    dict(src=SOURCE.replace("return f", "f = other\n        return f")),
    dict(src=SOURCE.replace("return f", "return f.__name__")),
    dict(src=SOURCE.replace("def echo(sample)", "def echo(sample, extra)")),
    dict(src=SOURCE.replace("return action(20)", "return action(*values)")),
    dict(src=SOURCE.replace("return action(20)", "return action(flag=True)")),
    dict(src=SOURCE.replace("def store(f)", "async def store(f)")),
    dict(src=SOURCE.replace("return f", "def wrapped(x): return f(x)\n        return wrapped")),
    dict(src=SOURCE.replace("return f", "if flag: return f\n        return other")),
    dict(src=SOURCE.replace("return f", "yield f\n        return f")),
    dict(src=SOURCE + "echo = unknown\n"),
    dict(src=SOURCE.replace("def echo", "async def echo")),
])
def test_no_activation_from_unsafe_evidence(tmp_path, args):
    out, slot, pairs = trial(tmp_path, **args)
    s = out.pt_solver
    assert not s.contracts.counters.get("decorated_proposals")
    assert not s.get_slot_val(slot).v_exact
    assert not any(names for names in pairs)


def test_reject_decorated_seed_plan():
    with pytest.raises(ValueError):
        FixpointPlan(decorated_seeds=1)
