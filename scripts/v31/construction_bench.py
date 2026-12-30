"""Paired construction-only performance experiment on mask-locked Dev-6.

Each invocation starts a fresh process. The source tree is selected by PYTHONPATH.
No timing includes input validation, hashing, import, fixpoint solving or model access.
"""

from __future__ import annotations

import json
import os
import sys
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from scripts.v3.arms import configuration
from scripts.v31.constraint_receipts import REPORT, digest
from scripts.v31.native import DEV, ROOT, write
from scripts.v31.native_report import fingerprint

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.global_base import constraints_decorators

FILES = (
    "pythonstan/tcb_core/global_base/constraint_builder.py",
    "pythonstan/tcb_core/global_base/constraints_decorators.py",
)


def identity():
    files = {
        p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest()
        for p in sorted((ROOT / "pythonstan").rglob("*.py"))
    }
    for fn in ("scripts/v3/arms.py", "scripts/v31/constraint_receipts.py"):
        files[fn] = sha256((ROOT / fn).read_bytes()).hexdigest()
    changes = {fn: files.pop(fn) for fn in FILES}
    return dict(fixed=fingerprint(files), changed=changes)


def now():
    return process_time_ns(), perf_counter_ns()


def snapshot(s, units, roots, residuals, constraints):
    return dict(
        scopes=len(units),
        roots=len(roots),
        residuals=len(residuals),
        constraints=digest(constraints),
        atoms=digest(s.intern.get_atom(core.ids.AtomId(i)) for i in range(s.intern.atom_count())),
        slots=digest(s.intern.get_slot(core.ids.SlotId(i)) for i in range(s.intern.slot_count())),
        ports=digest(s.intern._ports),
    )


def measure(root):
    cfg = configuration("H", 200)
    metrics = core._Telemetry(
        core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
    )
    start = now()
    s, _, _, residuals = core._frontend(str(root.resolve()), metrics, cfg.pointer, cfg.ai)
    front = now()
    sy = s.sym_index
    units = tuple(map(sy.get_scope_unit, sy.scope_ids_in_project()))
    roots = core.discover_entry_roots(cfg.pointer, sy, s.intern)
    if cfg.pointer.entry_point_discovery is core.options.EntryPointDiscoveryMode.MODULE_TOP_ONLY:
        roots = tuple(r for r in roots if r.open_caller)
    ready = now()
    constraints = core.ConservativeConstraintBuilder().build_project_constraints(
        units,
        sy,
        s.intern,
        s.norm,
        entry_roots=roots,
        module_trees=s.module_trees,
        pointer_opts=cfg.pointer,
    )
    final = now()
    elapsed = {}
    for n, entry in enumerate(("cpu", "wall")):
        elapsed[entry + "_front_ns"] = front[n] - start[n]
        elapsed[entry + "_roots_ns"] = ready[n] - front[n]
        elapsed[entry + "_builder_ns"] = final[n] - ready[n]
        elapsed[entry + "_total_ns"] = final[n] - start[n]
    return snapshot(s, units, roots, residuals, constraints), elapsed


def run(root, dest, uid, block, arm):
    index = DEV.index(uid)
    order = ("original", "snapshot") if (index + block) % 2 == 0 else ("snapshot", "original")
    assert 0 <= block < 3 and arm in order
    assert hasattr(constraints_decorators, "FunctoolsSnapshot") == (arm == "snapshot")
    assert Path(core.__file__).resolve().is_relative_to(ROOT)
    expected = json.loads(REPORT.read_text())[str(uid)]
    tree = Lens(root, legacy_locations=True).digest
    assert tree == expected["tree"]
    code = identity()
    result, elapsed = measure(root)
    result["tree"] = tree
    if result != expected:
        raise AssertionError([k for k in expected if expected[k] != result[k]])
    row = dict(
        uid=uid,
        arm=arm,
        block=block,
        order=order.index(arm),
        code=code,
        publication=fingerprint(result),
        **elapsed,
    )
    print(
        uid,
        arm,
        block,
        round(row["cpu_builder_ns"] / 1e9, 4),
        round(row["cpu_total_ns"] / 1e9, 4),
        flush=True,
    )
    target = dest / f"{uid}.{block}.{arm}.json"
    if target.exists():
        raise FileExistsError("Use a fresh output location")
    write(target, row)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Use CPython 3.12 with assertions and PYTHONHASHSEED=0")
    run(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])
