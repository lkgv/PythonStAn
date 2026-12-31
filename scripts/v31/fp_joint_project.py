"""Solve one joint project arm with only masked inputs and signed policy records."""
from __future__ import annotations

import sys
from functools import partial

from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_joint_config import NAMES, configure, trace, validate
from scripts.v31.fp_library import library
from scripts.v31.fp_library_native import observe
from scripts.v31.fp_matrix import COLLAPSED, MAIN, calculate, controls
from scripts.v31.fp_pairs import check
from scripts.v31.fp_policy import dev_config
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, write


def project(out, edges, *, merged):
    result = observe(out, edges, merged=merged)
    s = out.pt_solver
    roots = {}
    for cert in s.contracts.owned.values():
        w = cert.write
        if w.family == "PackageClass":
            assert w.inputs_current(s) and not w.narrow and not cert.removed
            slot = s._intern.get_slot(w.slot)
            index, = w.exact.v_exact
            val = s.get_slot_val(w.slot)
            assert val.v_exact.contains(index)
            roots[str(slot.owner_id)] = (s._intern.get_atom(index).qualname, bool(val.omega_open))
    result["package"] = roots
    result["filtered"] = {str(k): v for k, v in s._decorator_projections.items()}
    return result


def run(arm, uid, mode, name):
    if arm not in MAIN or uid not in DEV or mode not in ("library", "full") or name not in NAMES:
        raise ValueError((arm, uid, mode, name))
    path = WORK / name / mode / arm / f"{uid}.json"
    root = MASK / str(uid)
    require_tree(uid, root)
    if mode == "library":
        root = library(uid, root)

    def build(a):
        return controls(a) if a in ("B", "U") else dev_config(uid, a, root, mode)

    if path.is_file():
        raise FileExistsError(path)
    phases = []
    selected = configure(build, arm, name, None, mode == "library", phases)
    with trace(phases):
        probe = partial(project, merged=arm in COLLAPSED)
        row = calculate(root, uid, arm, selected, project=probe)
    check(row)
    validate(row, arm, name, library=mode == "library")
    assert row["projection"]["policies"]["closed"] == row["reach"]["after"]
    assert row["dispatch"]["owned"].get("PackageClass", 0) == len(row["projection"]["package"])
    row["joint_recipe"] = name
    write(path, row)
    print(name, uid, mode, arm, row["solver_s"], row["domain"]["inserted"],
          row["dispatch"]["owned"], row["dispatch"]["omitted"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 5:
        raise SystemExit("Use Python 3.12 and assertions, then ARM UID MODE NAME")
    run(sys.argv[1], int(sys.argv[2]), *sys.argv[3:])
