"""Exercise class re-export ambiguity with installed and withdrawn positive receipts."""
from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import FixpointPlan, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

MODULE = """class radio:
    def tune(self):
        return 39
"""
PACKAGE = "from .radio import *\n"
METADATA = ("from . import __info__\n"
            "globals().update(dict((k, v) for k, v in __info__.__dict__.items()))\n")
INFO = "__title__ = 'Receiver'\n__version__ = 'v9'\n"
MAIN = """import record
def dispatch():
    return record.radio().tune()
"""


def setup(root, module=MODULE, package=PACKAGE, info=INFO, main=MAIN, opt=True, local=False):
    folder = root / "record"
    folder.mkdir()
    (root / "demo.py").write_text(main)
    (folder / "__init__.py").write_text(package)
    (folder / "radio.py").write_text(module)
    (folder / "__info__.py").write_text(info)
    cfg = PointerAnalysisOptions(fixpoint=FixpointPlan(package_classes=opt))
    result = DemandDrivenOrchestrator().run_project(
        str(root), enable_local_refine=local, enable_smt=local, enable_backfill=local,
        pointer_opts=cfg, max_refinement_queries=200,
    )
    assert result.pt_solver.settled_publication()
    return result


def added(s):
    return [o for o in s.contracts.owned.values() if o.write.family == "PackageClass"]


def pairs(edges):
    return {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges if e.provenance == "Exact"}


@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("suffix", ["", METADATA])
def test_package_read_is_positive_and_retractable(tmp_path, local, suffix):
    out = setup(tmp_path, package=PACKAGE + suffix, local=local)
    s = out.pt_solver
    receipt, = added(s)
    assert s._slot(receipt.write.slot).omega_open
    assert not receipt.write.narrow and not receipt.removed
    assert s._tamper_indexer.has_escaped_globals("record") == bool(suffix)
    expect = {("demo.dispatch", name) for name in ("record.radio.radio", "record.radio.radio.tune")}
    client = CallGraphClient()
    assert expect <= pairs(s.call_edges()) & pairs(client.extract_call_graph(out, current=True))
    s.invalidate_certificate(receipt.ident)
    assert s.settled_publication() and not added(s)
    assert expect.isdisjoint(pairs(s.call_edges()))
    assert expect.isdisjoint(pairs(client.extract_call_graph(out, current=True)))


def test_unrelated_unknown_export_does_not_prove_or_refute_a_class(tmp_path):
    source = "from external import unrelated_name\n" + MODULE
    s = setup(tmp_path, module=source).pt_solver
    assert s._sym_index.has_open_star_import(s._by_name["record"].scope_id)
    assert len(added(s)) == 1
    assert ("demo.dispatch", "record.radio.radio") in pairs(s.call_edges())


def test_class_and_module_namespace_collision_without_rule(tmp_path):
    s = setup(tmp_path, opt=False).pt_solver
    assert not added(s)
    assert ("demo.dispatch", "record.radio.radio") not in pairs(s.call_edges())


@pytest.mark.parametrize("patch", [
    {"package": "from .radio import radio\n"},
    {"package": PACKAGE + "radio = other\n"},
    {"package": PACKAGE + "del radio\n"},
    {"package": PACKAGE + "globals().update(extra)\n"},
    {"package": PACKAGE + METADATA.replace("(k, v)", "(v, k)")},
    {"package": PACKAGE + METADATA.replace("items()", "items() if probe(k)")},
    {"package": PACKAGE + METADATA, "info": "radio = 8\n"},
    {"package": PACKAGE + METADATA, "info": "__title__ = alter()\n"},
    {"package": PACKAGE + METADATA, "info": "__title__ = 3\n__import__('os')\n"},
    {"package": PACKAGE + METADATA, "module": "globals=other\n" + MODULE},
    {"package": PACKAGE + METADATA, "module": "dict=other\n" + MODULE},
    {"module": "__all__=[]\n" + MODULE},
    {"module": "__all__=other\n" + MODULE},
    {"module": "@opaque\n" + MODULE},
    {"module": MODULE + "radio = other\n"},
    {"module": "def radio(): return 7\n"},
    {"module": MODULE.replace("class radio:", "class radio(metaclass=Meta):")},
    {"main": MAIN.replace("dispatch()", "dispatch(record)")},
    {"main": MAIN.replace("import record", "import record\nrecord.radio=other")},
    {"main": MAIN.replace("import record", "import record\nrecord=other")},
])
def test_no_episode_from_unknown_namespace(tmp_path, patch):
    assert not added(setup(tmp_path, **patch).pt_solver)


@pytest.mark.parametrize("which", ("module", "export"))
def test_late_speculative_dependency_retracts_witness(tmp_path, which):
    s = setup(tmp_path).pt_solver
    owner, = added(s)
    deps = dict(owner.write.inputs)
    atom, = owner.write.exact.v_exact
    slot, = [k for k in deps if deps[k].v_exact.contains(atom) == (which == "export")]
    other, = [v for k, v in deps.items() if k != slot]
    s.add_base_fact(slot, Value(v_heur=other.v_exact))
    s.solve_to_fixpoint()
    assert s.settled_publication() and not added(s)
    assert ("demo.dispatch", "record.radio.radio") not in pairs(s.call_edges())


def test_switch_is_checked():
    with pytest.raises(ValueError):
        replace(FixpointPlan(), package_classes=1)
