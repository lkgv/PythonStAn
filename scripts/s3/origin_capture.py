"""Read the value lattice after an independent, unscored reproduction of a settled run.

Capture all lexical scopes without a site or observation filter. The same
observer covers all three projects and both builds. No runtime or scoring
record is available to this program until a separate, later evidence join.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import sys
from time import process_time_ns
from unittest.mock import patch

from pythonstan.clients_and_eval import type_inference_client as client
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import AtomId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from scripts.s3 import launch
from scripts.v31 import s3_design, s3_solve
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_freeze import frozen
from scripts.v31.s3_sources import PANEL

ARMS = ("B", "P0", "L")
TAG = "s4origin"
EMPTY = ProductLatticeVal.bottom()


class Values:
    def __init__(self, lookup):
        self.lookup = lookup
        self.ids = {}
        self.rows = []

    def types(self, atoms):
        return sorted({self.lookup.atom_type(AtomId(n)) for n in atoms})

    def index(self, value):
        if value is None:
            return None
        key = tuple(sorted(value.v_exact)), tuple(sorted(value.v_heur)), tuple(sorted(value.omega_open))
        if key not in self.ids:
            self.ids[key] = len(self.rows)
            self.rows.append(dict(exact=self.types(key[0]), speculative=self.types(key[1]),
                                  ports=len(key[2]), closed=value.is_closed_exact(), empty=value == EMPTY))
        return self.ids[key]


def bindings(scope):
    params = set(client._param_names(scope))
    result = defaultdict(list)
    for field, names in (("parameter", params), ("local", scope.local_vars), ("global", scope.global_vars),
                         ("cell", scope.cell_vars), ("free", scope.free_vars)):
        for name in names:
            result[name].append(field)
    return result


def sources(scope, table):
    refined = table.lookup.output.refined_queries
    writers = defaultdict(list)
    for st in scope.stmts:
        names = ("<return>",) if isinstance(st, ir.IRReturnStmt) else ir.stmt_write_vars(st)
        for name in names:
            writers[name].append([st.stmt_id, st.span.start_line, type(st).__name__,
                                  list(ir.stmt_read_vars(st)), table.index(refined.get(st.stmt_id))])
    return writers


def coarse(scope, lookup):
    slots = lookup.scoped.get(scope.scope_id, {})
    values = {name: lookup.value(parts) for name, parts in slots.items()}
    for name, cell in scope.free_bindings:
        if cell in lookup.cells:
            values[name] = lookup.value((*slots.get(name, ()), lookup.cells[cell]))
    return values


def extract(scope, table, rets):
    lookup = table.lookup
    raw = coarse(scope, lookup)
    local = dict(client._scope_values(scope, lookup, rets))
    incomplete = False
    if scope.kind is ir.ScopeKind.FUNCTION:
        local["<return>"], incomplete = client._return_type(scope, lookup, local)
    kinds, writers = bindings(scope), sources(scope, table)
    body = {}
    for name in sorted(raw.keys() | local.keys() | writers.keys() | scope.local_vars):
        body[name] = [table.index(raw.get(name, EMPTY)), table.index(local.get(name, EMPTY)),
                      kinds[name], writers[name]]
    lexical = "<module>" if scope.kind is ir.ScopeKind.MODULE else scope.qualname.removeprefix(
        scope.module_qualname + ".")
    return [scope.module_qualname, lexical, scope.scope_id, incomplete, body]


def inspect(out):
    lookup = client._TypeLookup(out)
    units = [out.sym_index.get_scope_unit(sid) for sid in out.sym_index.scope_ids_in_project()]
    rets = client._build_return_map(units, lookup)
    table = Values(lookup)
    items = [extract(s, table, rets) for s in units if s.kind in (ir.ScopeKind.FUNCTION, ir.ScopeKind.MODULE)]
    return dict(values=table.rows, scopes=items)


def capture(base, uid, mode, label):
    assert uid in PANEL and mode in ("full", "library") and label in ARMS
    name = f"{uid}:{mode}:{label}:200"
    frozen()
    launch.receipt()
    s3_design.lock(base, TAG)
    dest = s3_solve.filename(base, TAG, mode, uid, label, 200)
    target = s3_solve.filename(base, TAG+"_values", mode, uid, label, 200)
    if dest.exists() or target.exists():
        raise FileExistsError(dest)
    sessions = []
    standard = s3_solve.measure

    def remember(out, *args, **kwargs):
        result = standard(out, *args, **kwargs)
        sessions.append(out)
        return result

    with patch.object(s3_solve, "measure", remember):
        launch.launch(base, TAG, name)
    out, = sessions
    snap = out.pt_solver.settled_publication()
    assert snap is not None and dest.is_file()
    start = process_time_ns()
    materials = out.read_current(inspect)
    cost = process_time_ns() - start
    assert out.pt_solver.settled_publication() is snap
    record = dict(label=name, raw_file=sha256(dest.read_bytes()).hexdigest(), cpu_ns=cost,
                  materials=materials, signature=digest(materials))
    use(target, record)
    print("Unscored read", name, len(materials["scopes"]), len(materials["values"]), cost, flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 5:
        raise ValueError("Use a private root, Scale-3 identifier, mode and protected arm")
    capture(Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], sys.argv[4])
