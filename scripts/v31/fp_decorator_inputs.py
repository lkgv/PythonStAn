"""Inspect actual compiler stage collisions in memory before solving or seeding."""
from __future__ import annotations

import sys
from collections import Counter
from unittest.mock import patch

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base import class_lifecycle_hooks as cl
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_library import library
from scripts.v31.fp_micro import source_only
from scripts.v31.input_audit import files, require_tree
from scripts.v31.native import DEV, dyn, write

DEST = WORK / "stage80"


class Done(BaseException):
    """Deliberate snapshot stop before any solver input."""


def compare(source, scopes, index):
    planned, applies, effects = {}, {}, []
    for u in scopes:
        cl._collect_dec_chains(u, index, planned, applies, effects)
    idx = index.intern
    outer = {st.stmt_id: u.qualname + "." + st.target_var for u in scopes for st in u.stmts
             if isinstance(st, (ir.IRFuncDef, ir.IRClassDef))}
    labels = []
    for c in source:
        if c.kind is not ConstraintKind.BASE_FACT or c.stmt_id not in planned:
            continue
        slot = idx.get_slot(c.dst_slot)
        actual = idx.get_slot(planned[c.stmt_id])
        if slot.key_label.startswith("$dec_chain:"):
            assert slot.owner_id == actual.owner_id and c.stmt_id in outer
            labels.append((outer[c.stmt_id], c.stmt_id, slot.key_label, actual.key_label))
    return dict(raw=len(source), lifecycle=len(planned), stages=len(applies),
                extra=len(effects), overlaps=sorted(labels))


def inspect(root):
    before = files(root)
    output = []

    def observe(source, scopes, idx):
        output.append(compare(source, scopes, idx))
        raise Done()

    with patch.object(cl, "_rewrite_decorator_constraints", observe):
        try:
            DemandDrivenOrchestrator().run_project(str(root), enable_local_refine=False, enable_smt=False)
        except Done:
            assert len(output) == 1 and files(root) == before
            return dict(source=digest(before), **output[0])
    raise AssertionError("constraint construction was skipped")


def dev(mode):
    for uid in DEV:
        root = MASK / str(uid)
        require_tree(uid, root)
        if mode == "library":
            root = library(uid, root)
        yield str(uid), root


def small():
    for case in dyn.discover_pydysem_cases():
        with dyn.isolated_case_workspace(case) as root:
            source_only(root)
            yield case.case_id, root


def capture(mode, snapshot):
    counts = Counter()
    data = {}
    for uid, root in small() if mode == "micro" else dev(mode):
        row = inspect(root)
        counts.update({key: val for key, val in row.items() if type(val) is int})
        assert uid not in data
        data[uid] = row
        if row["overlaps"] or mode != "micro":
            print(mode, uid, row["lifecycle"], len(row["overlaps"]), flush=True)
    assert len(data) == (160 if mode == "micro" else 6)
    dest = DEST / snapshot / (mode + ".json")
    assert not dest.exists()
    write(dest, data)
    print(mode, snapshot, len(data), counts, digest(data), flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2 or sys.argv[1] not in ("separate", "unified"):
        raise SystemExit("Specify separate or unified for the checked-out source")
    for kind in ("full", "library", "micro"):
        capture(kind, sys.argv[1])
