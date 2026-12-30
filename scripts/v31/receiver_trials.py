"""Matched receiver-binding interventions. No provider or labels enter argument binding."""

import json
import sys
from collections import Counter, defaultdict

from scripts.v31.native import ART, DEV, canonical
from scripts.v31.native_report import fingerprint

from pythonstan.tcb_core.lattice.intern_table import AtomId


def _source(seed):
    if not seed:
        return []
    return [x for x in seed.decisions if x[6:] in (["source"], ("source",)) and x[5]]


def _slots(out, rows):
    wanted = {r[2] for r in rows}
    sites = {}
    for sid in out.sym_index.scope_ids_in_project():
        unit = out.sym_index.get_scope_unit(sid)
        for stmt in unit.stmts:
            if stmt.stmt_id in wanted:
                sites[stmt.stmt_id] = sid
    return sites


def _trace(out, site, scope, slot, target):
    data = out.pt_solver.call_site_evidence(scope, site)
    v = out.pt_solver.get_slot_val(slot)
    descriptors = [out.intern.get_atom(AtomId(i)) for i in v.v_heur]
    kinds = sorted({x.kind.value for x in descriptors if canonical(x.qualname) == target})
    return dict(
        errors=sorted({e.kind.value for e in data.binding_errors}),
        kind=kinds,
        ports=len(v.omega_open),
        target_closed=data.callee_closed,
        opaque=data.opaque_effect,
        anchor_closed=v.is_closed_exact(),
    )


def evidence(out, injector, rule):
    events = [e for e in out.telemetry_events if e.event_name == "method_binding"]
    actions = {sid: mode for e in events for mode, sid in e.counters}
    rows = _source(injector)
    if not rows:
        return dict(rule=rule, counts={}, items=[])
    sites = _slots(out, rows)
    raw = defaultdict(set)
    for site, edge in out.pt_solver.call_edges_by_statement():
        raw[site, canonical(edge.callee_qualname)].add(edge.provenance)
    result = []
    for scope, line, site, slot, name, *_ in rows:
        callee = canonical(name)
        trace = _trace(out, site, sites[site], slot, callee)
        result.append(
            dict(
                scope=canonical(scope),
                callee=callee,
                line=line,
                stmt=site,
                action=actions.get(site, "plain"),
                raw=sorted(raw[site, callee]),
                **trace,
            )
        )
    return dict(rule=rule, counts=Counter(actions.values()), items=result)


def experiment(rule, seconds):
    if rule not in {"plain", "coarse", "seen"} or seconds not in (0, 60, 300, 3600):
        raise ValueError("unknown rule or budget")
    return f"method_{rule}_{seconds}"


def series(uid, arm, seconds, rules):
    from scripts.v31.native_arms import run

    original = None
    for rule in rules:
        name = experiment(rule, seconds)
        dst = ART / f"stage3/{name}/{arm}/{uid}.json"
        if not dst.exists():
            run(
                uid,
                arm,
                cpu_ms=seconds * 1000 or None,
                experiment=name,
                binding=rule,
                global_only=seconds == 0,
            )
        rec = json.loads(dst.read_text())
        if rec["receiver"]["rule"] != rule or rec["publication_guard"] != "v31":
            raise ValueError("wrong treatment")
        current = fingerprint(rec["accepted"])
        if original and current != original:
            raise ValueError("different source or fallback choices")
        print(
            "method",
            uid,
            arm,
            rule,
            rec["receiver"]["counts"],
            len(rec["closed_failures"]),
            flush=True,
        )
        original = current


if __name__ == "__main__":
    seconds = int(sys.argv[1])
    arms = sys.argv[2].split(",")
    rules = sys.argv[3].split(",")
    if not set(arms) <= {"H", "A", "S2", "O2", "AO2", "U"}:
        raise ValueError("unknown treatment")
    for item in list(map(int, sys.argv[4:])) or DEV:
        for treatment in arms:
            series(item, treatment, seconds, rules)
