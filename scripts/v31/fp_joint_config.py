"""Rebuild the coupled policy from an existing lock. No reference or network imports."""
from __future__ import annotations

from contextlib import contextmanager
from collections import Counter
from time import process_time_ns
from dataclasses import replace
from unittest.mock import patch

from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
from pythonstan.tcb_core.gates import property_call_v31
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.global_base.contract_store import ContractStore
from pythonstan.tcb_core.options import ContractKind as K
from scripts.v31.fp_bounded_trial import stage
from scripts.v31.fp_domain import digest
from scripts.v31.fp_property_trial import phase, queries

DIRECTED = "joint"
SEARCH = "joint_scan"
NAMES = (DIRECTED, SEARCH)


def configure(build, arm, recipe, entry, library, phases):
    cfg, seed, advisor, locked = build(arm)
    p = replace(cfg.pointer, external_library_callers=library, separate_decorator_returns=True,
                literal_methodcaller=True, expand_starred_generators=True)
    enabled = arm not in ("B", "U")
    expanded = recipe == SEARCH and enabled
    calls = ()
    if enabled:
        route = {"-V": "P0", "-O": "L"}.get(arm, arm)
        verifier = seed if arm == route else build(route)[1]
        if not expanded:
            calls = tuple(queries(verifier.plan))
        fresh = calls
        if entry:
            fresh += tuple(replace(q, kind=K.FINITE_METHOD) for q in calls)
        plan = replace(p.fixpoint, queries=p.fixpoint.queries + fresh, package_classes=True,
                       decorated_seeds=True, enumerate_property_calls=expanded,
                       finite_root=entry, enumerate_finite_methods=bool(entry and expanded))
        p = replace(p, fixpoint=plan)
    else:
        assert p.fixpoint is None
    directions = [(q.scope, q.subject, q.members) for q in calls]
    switches = dict(external=library, entry=entry, stage_identity=True, methodcaller=True,
                    starred=True, plan=enabled, search=expanded)
    meta = dict(locked, extension_switches=switches, extension_directions=directions,
                extension_sha256=digest([directions, switches]), extension_phases=phases)
    return replace(cfg, pointer=p), seed, advisor, meta


def validate(row, arm, name, entry=None, library=False):
    switches = row["extension_switches"]
    directions = row["extension_directions"]
    assert row["extension_sha256"] == digest([directions, switches])
    assert bool(row["extension_phases"]) == switches["plan"] == (arm not in ("B", "U"))
    assert switches["entry"] == entry and switches["external"] == library
    if name == SEARCH:
        assert not directions
    elif switches["plan"]:
        assert not switches["search"]
    for turn in row["extension_phases"]:
        if not entry:
            assert not turn["finite"]["completed"]
        assert all(not x[2].startswith("Enumerated") for x in turn["finite"]["owners"]
                   if name != SEARCH)


METERS = (
    "property_sites_examined", "property_shape_refused", "property_candidates_attempted",
    "property_candidates_refused", "property_candidates_admitted", "property_directed_attempts",
)
CLOCKS = ("property_cpu_ns", "contracts_cpu_ns", "commit_cpu_ns", "propagate_cpu_ns")


def _location(exc):
    # A structural reason only. Never retain frames or object data in a receipt.
    tb = exc.__traceback__
    name = "unknown"
    while tb is not None:
        frame = tb.tb_frame.f_code
        if frame.co_name != "require":
            name = frame.co_name + "@" + str(tb.tb_lineno)
        tb = tb.tb_next
    return name


class PropertyVisits:
    def __init__(self):
        self.original = property_call_v31._verify
        self.sites = set()
        self.accepts = set()
        self.votes = Counter()

    def verify(self, ctx, unit, call, matching, label, base):
        site = call.stmt_id
        self.sites.add(site)
        try:
            result = self.original(ctx, unit, call, matching, label, base)
        except Refused as exc:
            if matching:
                self.votes[site, "refused", _location(exc)] += 1
            raise
        self.accepts.add(site)
        if matching:
            self.votes[site, "verified", result.family] += 1
        return result

    def receipt(self):
        return dict(distinct=sorted(self.sites), accepted=sorted(self.accepts),
                    directed=[(*k, v) for k, v in sorted(self.votes.items())])


@contextmanager
def trace(phases):
    """Per-phase counts and process CPU. Exclude native repropagation from verification."""
    visits = PropertyVisits()
    original = AdmittedContracts.propagate
    commit = ContractStore.commit
    settle = AdmittedContracts._settle
    timers = dict.fromkeys(CLOCKS, 0)

    def timed_commit(*args):
        start = process_time_ns()
        result = commit(*args)
        timers["commit_cpu_ns"] += process_time_ns() - start
        return result

    def timed_settle(checker, items):
        properties = getattr(items, "gi_code", None) is property_call_v31.writes.__code__
        prior = timers["commit_cpu_ns"]
        start = process_time_ns()
        result = settle(checker, items)
        elapsed = process_time_ns() - start - (timers["commit_cpu_ns"] - prior)
        timers["contracts_cpu_ns"] += elapsed
        if properties:
            timers["property_cpu_ns"] += elapsed
        return result

    def propagate(checker):
        s = checker.ctx.s
        before = dict(s.contracts.counters)
        times = timers.copy()
        start = process_time_ns()
        n = original(checker)
        timers["propagate_cpu_ns"] += process_time_ns() - start
        costs = {k: timers[k] - times[k] for k in CLOCKS}
        counts = {k: s.contracts.counters.get(k, 0) - before.get(k, 0) for k in METERS}
        assert counts["property_candidates_attempted"] == (
            counts["property_candidates_refused"] + counts["property_candidates_admitted"])
        assert 0 <= costs["property_cpu_ns"] <= costs["contracts_cpu_ns"]
        assert costs["contracts_cpu_ns"] + costs["commit_cpu_ns"] <= costs["propagate_cpu_ns"]
        assert s.settled_publication() is not None
        phases.append(dict(property=phase(s), finite=stage(checker), audit=visits.receipt(), **counts, **costs))
        return n

    with patch.object(AdmittedContracts, "propagate", propagate), \
            patch.object(property_call_v31, "_verify", visits.verify), \
            patch.object(ContractStore, "commit", timed_commit), \
            patch.object(AdmittedContracts, "_settle", timed_settle):
        yield
