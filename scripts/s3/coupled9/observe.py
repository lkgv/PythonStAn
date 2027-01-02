"""Extract project clients after solver termination. No metrics feed the solve."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from time import perf_counter, process_time_ns

from scripts.s3.coupled9.adapters import StudyLookup
from scripts.s3.coupled9.trialdriver import api
from scripts.s3.coupled9.trialdriver.ablation import Admissions
from scripts.v31 import fp_matrix, native, s3_project
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import (
    BUDGET,
    _treatment_metrics,
    counters,
    evidence,
    parameters,
    receipts,
    verdicts,
)

from pythonstan.tcb_core.gates import witness_publication_v31 as pub


def matched(out, expected):
    # Keep the Study A nonclosing obligation guards in the paired audit.
    def project(locked):
        log = StudyLookup(locked)
        assert native.TypeInferenceClient._project(log) == expected
        return log

    return out.read_current(project)


def measure(raw, out, edges, records, roots, seed, advisor, experiment):
    log = matched(out, records)
    s = out.pt_solver
    raw.update(
        reach=verdicts(out, edges, roots),
        domain=experiment.receipt(out),
        local_budget=counters(out),
        frames=s._frames.stats(),
        dispatch=receipts(s, edges),
        formals=log.formals.details,
        withdrawal=log.changes,
        legacy=sorted(
            (r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
            for r in log.original
        ),
        parameters=sorted(parameters(out)),
        methods=[
            (a, b)
            for ev in out.telemetry_events
            if ev.event_name == "method_binding"
            for a, b in ev.counters
        ],
        events=Counter(ev.event_name for ev in out.telemetry_events),
        **_treatment_metrics(seed, advisor),
        receiver=evidence(out, seed, "coarse"),
        attempts=experiment.attempts,
        admissions=experiment.admitted,
        routing=[
            (s._scopes[sid].qualname, stmt, ver) for sid, stmt, ver in sorted(s._frames.routes)
        ],
        role_scopes=sorted(
            (unit.qualname, role.value, uid in s._frames.scopes)
            for uid, unit in s._scopes.items()
            if (role := s._context_selector.role(unit)) is not None
        ),
        phase_counts=[
            (e.event_name, list(e.counters))
            for e in out.telemetry_events
            if e.event_name
            in ("solve", "seed_replay", "verified_writeback", "activation", "seed_proposals")
        ],
    )
    if raw["local_budget"]:
        assert raw["local_budget"]["cpu_limit_ms"] == BUDGET
    return raw


METERS = (
    "property_sites_examined",
    "property_shape_refused",
    "property_candidates_attempted",
    "property_candidates_refused",
    "property_candidates_admitted",
    "property_directed_attempts",
)
CLOCKS = ("property_cpu_ns", "contracts_cpu_ns", "commit_cpu_ns", "propagate_cpu_ns")


def properties(row, s):
    counts = dict(s.contracts.counters)
    for k in METERS + CLOCKS:
        row[k] = counts.get(k, 0)
    trips = s.contracts.property_visits
    assert row["property_candidates_attempted"] == sum(trips.values())
    assert row["property_candidates_admitted"] == sum(
        n for (_, _, r), n in trips.items() if r != "refused"
    )
    assert row["property_candidates_refused"] == sum(
        n for (_, _, r), n in trips.items() if r == "refused"
    )
    assert row["property_directed_attempts"] == sum(
        n for (_, v, _), n in trips.items() if v == "directed"
    )
    assert (
        row["contracts_cpu_ns"]
        >= row["property_cpu_ns"]
        >= sum(
            counts.get("property_" + k + "_check_ns", 0)
            for k in ("primary", "directed", "enumerated")
        )
    )
    assert (
        row["contracts_cpu_ns"] + row["commit_cpu_ns"]
        <= row["propagate_cpu_ns"]
        <= row["solver_cpu_ns"]
    )
    if not row["exhaustive_property"]:
        assert all(t != "enumerated" for _, t, _ in trips)
    if row["exhaustive_property"] or row["label"] in ("B", "U", "NoV", "P0", "C0", "-V"):
        assert not row["property_directed_attempts"]
    row.update(counters=counts, property_visits=sorted((*k, v) for k, v in trips.items()))
    row["property_unique_candidates"] = len({k[0] for k in trips})
    row["property_unique_admitted"] = len({k[0] for k in trips if k[2] != "refused"})


def witnesses(row, s):
    batch = pub.current(s)
    if not batch:
        assert not row["stage_one"]
        row.update(witness_events=[], check_counts={}, checked={}, credited={}, certified={})
        return
    assert row["stage_one"]
    counts = dict(batch.metrics)
    # Count from the delivered contract kinds. A new physical producer must
    # be metered even when its inventory is added after the runner is sealed.
    from pythonstan.tcb_core.options import ContractKind

    expected = sum(
        kind == ContractKind.CHAIN_EVENT.value for host, kind, where, members in row["queries"]
    )
    assert expected == sum(
        val[1]
        for name, val in row["auxiliary"].items()
        if name.startswith("routes")
        or name
        in (
            "widgets04",
            "sketch03",
            "sketch09",
            "sketch10",
            "sketch15",
            "sketch14",
            "sketch12",
            "implicit11",
            "sketch11",
        )
    )
    assert counts.get("producer_attempts", 0) == expected
    expanded = sum(
        kind == ContractKind.CHAIN_EVENT.value for _, kind, _, _ in row["expanded_queries"]
    )
    assert counts.get("expanded_producer_attempts", 0) == expanded
    assert counts.get("expansion_new_open", 0) == len(batch.open_only)
    assert not batch.open_only or row["label"] == "OpenScan"
    row["expanded_only"] = sorted(batch.open_only)
    actual = set(s.call_edges_by_statement())
    records = []
    cert = {(c.event.site, c.event.target): c for c in batch.certificates}
    assert len(cert) == len(batch.certificates)
    for (site, e), r in zip(batch.edges, batch.proof, strict=True):
        assert r.site == site and (site, e) in actual and (e.provenance == "Exact") == r.exact
        if r.exact:
            assert r.receiver.ident is not None and r.proof.anchor is not None
            assert (r.site, r.target) not in batch.open_only
            if r.proof.request is not None:
                approval = cert[r.site, r.target]
                assert approval.event is r and approval.current(s)
        if r.operation.startswith("producer_"):
            assert not r.exact and r.receiver.ident is None and r.proof.anchor is None
        records.append(
            (site, e.caller_scope, e.callee_qualname, e.callsite_line, e.provenance, asdict(r))
        )
    assert pub.current(s) is batch
    row.update(
        witness_events=records,
        check_counts=counts,
        checked=Counter(r.operation for r in batch.proof),
        credited=Counter(r.operation for r in batch.proof if r.exact),
        certified=Counter(c.family for c in batch.certificates),
    )


def calculate(u, root, cfg, seed, advisor, meta, baseline):
    arm = meta["policy"]
    merged = arm in ("CL", "C0")
    agents = seed, None, advisor
    start = process_time_ns()
    clock = perf_counter()
    if arm == "B":
        assert baseline is None and seed is None and advisor is None
        out = native.DyPyBenchBatchRunner()._run_trusted(root, cfg, agents)
        treatment = Admissions(out.pt_solver)
        trial = None
    else:
        assert baseline is not None
        trial = api.run_cell(root, arm, cfg, agents, baseline, refinement_cpu_ms=fp_matrix.BUDGET)
        out = trial.output
        treatment = trial.domain
    duration = perf_counter() - clock
    elapsed = process_time_ns() - start
    s = out.pt_solver
    assert not s._budget_exhausted and s.settled_publication() is not None
    print("settled", u, meta["mode"], meta["label"], elapsed / 1e9, flush=True)
    edges = native.CallGraphClient().extract_call_graph(out, current=True)
    records = native.TypeInferenceClient().extract_project_types(out, current=True)
    raw = dict(
        solver_s=round(duration, 6),
        solver_cpu_ns=elapsed,
        elapsed_s=round(perf_counter() - clock, 6),
        edges=native.graph_rows(edges),
        raw=native.graph_rows(s.call_edges()),
        types=sorted(
            (r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
            for r in records
        ),
        exhausted=bool(s._budget_exhausted),
        settled=s.settled_publication() is not None,
        activation=asdict(out.activation_counters),
        preset=arm,
        uid=u,
        arm=arm,
        source_sha256=api.source_identity(root),
        cpu_ns=process_time_ns() - start,
        max_queries=cfg.max_refinement_queries,
        verify_negatives=not merged,
        k=200,
        **meta,
    )
    measure(raw, out, edges, records, None, seed, advisor, treatment)
    properties(raw, s)
    witnesses(raw, s)
    raw["projection"] = s3_project.measure(out, edges, merged=merged, baseline=arm == "B")
    assert raw["projection"]["policies"]["closed"] == raw["reach"]["after"]
    from scripts.s3.coupled9.support_audit import audit

    raw["support_audit"] = audit(s, raw["projection"])
    if meta["label"] in ("OpenScan", "L"):
        from scripts.s3.coupled9.support_audit import state_digest

        raw["invariance"] = state_digest(s, raw)
    raw["schedule"] = None
    if trial:
        integrity = trial.receipt()
        for k in ("source_sha256", "attempts", "admissions", "local_budget", "domain", "arm"):
            assert raw[k] == integrity[k], k
        assert merged == integrity["counterfactual"]
        raw["schedule"] = integrity["schedule"]
        assert raw["schedule"]["ordered"] == baseline["projection"]["universe"]["ordered"]
        raw["roster_sha256"] = digest(baseline["projection"]["universe"])
    else:
        raw["roster_sha256"] = digest(raw["projection"]["universe"])
    raw["total_s"] = round(perf_counter() - clock, 6)
    # A separate private audit record. Only materialize after all client reads.
    from scripts.s3.coupled9.frame_archive import CAPTURE, extract

    return raw, extract(s) if raw["label"] in CAPTURE else None
