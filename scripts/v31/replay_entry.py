"""Recompute the entry split on a mixed-caller example. Validate the matched protocol lock."""

import json
import tempfile
from collections import Counter
from pathlib import Path

from scripts.v31.check_public import ledger
from scripts.v31.matched import DEV, RECEIPTS, SPEC, design
from scripts.v31.native_report import fingerprint

from pythonstan.clients_and_eval.entry_context_v31 import entry_contexts
from pythonstan.tcb_core.gates.policy_v3 import Role
from pythonstan.tcb_core.lattice.product_lattice import lattice_leq
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

EXAMPLE = """from extension import read

def relay(x):
    return x

def run():
    relay(5)
    relay(x="ok")
    relay(read())
"""


def verify_entry(root):
    (root / "entry.py").write_text(EXAMPLE)
    out = DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False)
    revision = out.pt_solver.settled_publication()
    (ctx,) = entry_contexts(out)
    assert len(ctx.closed_sites) == 2 and len(ctx.other_sites) == 1
    x = dict(ctx.pure)["x"]
    v = dict(ctx.baseline)["x"]
    assert v.omega_open and not x.omega_open and not x.v_heur
    assert lattice_leq(x, v, out.intern)
    assert {out.intern.get_atom(i).const_val for i in x.v_exact} == {"ok", 5}
    assert ctx.inputs("unknown", 0) == (ctx.baseline, True)
    assert out.pt_solver.settled_publication() is revision
    print("Two precise calls share one entry, the third retains the original boundary")


def verify_lock():
    assert fingerprint(design()) == fingerprint(json.loads(SPEC.read_text()))
    receipts = ledger()
    rows = json.loads(RECEIPTS.read_text())
    assert len(rows) == len({(r["uid"], r["scope"]) for r in rows}) == 360
    assert Counter(r["uid"] for r in rows) == {u: 60 for u in DEV}
    assert sum(r["model"] is not None for r in rows) == 359
    for r in rows:
        assert receipts[r["request"]].startswith(f"roles.{r['uid']}.")
        Role(r["static"])
        if r["model"] is not None:
            Role(r["model"])
    print("Matched design", fingerprint(design()), "360 role tickets")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python with assertions enabled")
    verify_lock()
    with tempfile.TemporaryDirectory() as folder:
        verify_entry(Path(folder))
