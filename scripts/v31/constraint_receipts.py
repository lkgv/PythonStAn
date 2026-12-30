"""Compare source-only global constraint construction independently of the local search.

Run the same file with each source tree on PYTHONPATH, on identical masked inputs.
Only ordered fingerprints and totals leave this process. No raw program text is recorded.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import fields
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from scripts.v3.arms import configuration
from scripts.v31.native import DEV, mask, write
from scripts.v31.native_report import PUB
from scripts.v31.replay_receiver import DECISIONS

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

REPORT = PUB / "constraint_receipts.json"


@lru_cache(maxsize=32)
def names(cls):
    return tuple(f.name for f in fields(cls))


def values(row):
    for field in names(type(row)):
        value = getattr(row, field)
        if isinstance(value, ProductLatticeVal):
            yield tuple(map(tuple, (value.v_exact, value.v_heur, value.omega_open)))
        else:
            yield value


def digest(rows):
    result = sha256()
    n = 0
    for n, row in enumerate(rows, 1):
        serialized = repr(tuple(values(row)))
        if " object at 0x" in serialized:
            raise ValueError("Unstable constraint representation")
        result.update((serialized + "\n").encode())
    return dict(n=n, sha256=result.hexdigest())


def collect(root):
    cfg = configuration("H", 200)
    metrics = core._Telemetry(
        core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
    )
    s, _, _, residuals = core._frontend(str(root.resolve()), metrics, cfg.pointer, cfg.ai)
    symbols = s.sym_index
    units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
    roots = core.discover_entry_roots(cfg.pointer, symbols, s.intern)
    if cfg.pointer.entry_point_discovery is core.options.EntryPointDiscoveryMode.MODULE_TOP_ONLY:
        roots = tuple(r for r in roots if r.open_caller)
    constraints = core.ConservativeConstraintBuilder().build_project_constraints(
        units,
        symbols,
        s.intern,
        s.norm,
        entry_roots=roots,
        module_trees=s.module_trees,
        pointer_opts=cfg.pointer,
    )
    return dict(
        scopes=len(units),
        roots=len(roots),
        residuals=len(residuals),
        constraints=digest(constraints),
        atoms=digest(s.intern.get_atom(core.ids.AtomId(i)) for i in range(s.intern.atom_count())),
        slots=digest(s.intern.get_slot(core.ids.SlotId(i)) for i in range(s.intern.slot_count())),
        ports=digest(s.intern._ports),
    )


def check(root=None, output=None):
    pins = json.loads(DECISIONS.read_text())
    results = {}
    for uid in DEV:
        path = root / str(uid) if root else mask(uid)
        tree = Lens(path, legacy_locations=True).digest
        assert tree == pins[str(uid)]["source"]
        totals = collect(path)
        results[str(uid)] = dict(tree=tree, **totals)
        print(uid, totals["constraints"]["n"], totals["constraints"]["sha256"][:16], flush=True)
    if output:
        write(output, results)
    else:
        assert results == json.loads(REPORT.read_text())
        print("Global constraints, atom, slot and port identifiers matched")


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0":
        raise SystemExit("Require assertions and PYTHONHASHSEED=0")
    if len(sys.argv) == 3:
        check(Path(sys.argv[1]), Path(sys.argv[2]))
    elif len(sys.argv) == 1:
        check()
    else:
        raise SystemExit("Use PYTHONHASHSEED=0 python -m scripts.v31.constraint_receipts")
