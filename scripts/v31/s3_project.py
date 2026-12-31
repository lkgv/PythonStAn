"""Source-site and certified-statement receipts for the development panel."""
from __future__ import annotations

from collections import defaultdict
from time import process_time_ns

from pythonstan.clients_and_eval import state_inclusion_auditor as sia
from pythonstan.clients_and_eval.library_types_v31 import exposed_formals
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.lattice import intern_table as ids
from scripts.v31.fp_dispatch_audit import key
from scripts.v31.fp_joint_project import project
from scripts.v31.native import canonical
from scripts.v31.runtime_inclusion import exit_sites
from scripts.v31.s3_schedule import universe


def statement(s, unit, call, by_id, supported):
    site = call.stmt_id
    evidence = s._call_evidence.get((unit.scope_id, site))
    slot = s._intern._slot_map.get(ids.make_call_target_slot_desc(site))
    anchor = s.get_slot_val(slot) if slot is not None else None
    known = anchor is not None and bool(anchor.v_exact) and anchor.is_closed_exact()
    closed = bool(evidence and evidence.callee_closed and known and not evidence.binding_errors)
    exact, heuristic = set(), set()
    for edge in by_id.get(site, ()):
        _, target, _ = key(edge)
        (exact if edge.provenance == "Exact" else heuristic).add(canonical(target))
    # A certificate on a nested attribute cannot close unrelated targets.
    mono = closed and len(exact) == 1 and not heuristic
    return dict(stmt=site, scope=canonical(unit.qualname), module=unit.module_qualname,
                span=_span(call), exact=sorted(exact), heuristic=sorted(heuristic),
                closed=closed, mono=mono, owned=sorted(supported.get(site, ())),
                opaque=bool(evidence and evidence.opaque_effect), anchor=known)


def dispatch(s):
    by_id = defaultdict(list)
    for site, edge in s.call_edges_by_statement():
        by_id[site].append(edge)
    supported = defaultdict(set)
    for cert, site, edge in s.contracts.supported_edges(s):
        supported[site].add((s.contracts.owned[cert].write.family, canonical(key(edge)[1])))
    return [statement(s, u, st, by_id, supported) for u in s._scopes.values()
            for st in u.stmts if isinstance(st, ir.IRCallStmt)]


def shape(out):
    s = out.pt_solver
    mro = {q: sorted(v) for q, v in sia.build_project_mro_map(out).items()}
    exits = [[*k, sia._cfg_reaches_normal_exit(s._sym_index.get_cfg(sid))]
             for k, sid in sorted(exit_sites(out).items())]
    return dict(mro=mro, exits=exits, external=sorted(exposed_formals(s._sym_index)))


def measure(out, edges, *, merged, baseline):
    s = out.pt_solver
    snap = s.settled_publication()
    assert snap is not None
    result = project(out, edges, merged=merged)
    result.update(sites=dispatch(s), statements=sum(len(u.stmts) for u in s._scopes.values()),
                  scopes=len(s._scopes),
                  telemetry=[(r.event_name, list(r.counters)) for r in out.telemetry_events
                             if r.event_name in {"refine_queries", "slice_footprint", "additive_rounds",
                                                 "inductive_gate", "refinement_budget", "oversize_root"}])
    if baseline:
        result["shape"] = shape(out)
        start = process_time_ns()
        result["universe"] = universe(s)
        result["query_cpu_ns"] = process_time_ns() - start
    assert s.settled_publication() is snap
    return result
