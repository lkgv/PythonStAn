"""Fresh native policies from signed production offers. The static arm reads no ballots."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

from scripts.s3.coupled9.adapters import prepared as bind_input
from scripts.s3.coupled9.inventory import ARMS, IDS, K, Q, U, annotate, cost, prepared, read, signed
from scripts.s3.coupled9.trialdriver.schedule import FUNCS, STMT_LIMIT
from scripts.v31 import fp_matrix, fp_policy
from scripts.v31.fp_domain import digest
from scripts.v31.native import DEV
from scripts.v31.s3_decisions import tasks
from scripts.v31.s3_panel import inputs

S = Path(os.environ["S"])
LIMIT = 200
DRIVER = MappingProxyType(
    {"NoV": "-V", "Scan": "L", "OpenScan": "L", "ProofScan": "L", "StaticScan": "Allocate"}
)
PORTFOLIO = MappingProxyType({"ProofScan": "L", "OpenScan": "L", "StaticScan": "Scan"})
EXHAUSTIVE = frozenset(("Scan", "ProofScan", "StaticScan"))
ALLOCATE = "Allocate"
COUNTS = "769ee83b1c4b300873fbce1643feb75f2c32664dfa54b9c060014a0722effabf"


def selection(d, u, mode):
    spec = signed("static05/static", u)
    inv = defaultdict(list)
    # The earlier directory reserves all selected offers. The paired solver
    # gets a prefix matching the number usable under this actual build.
    totals = read(U / "quota09.json", COUNTS)[str(u)]
    assert totals["full"] == len(spec["seeds"]) == spec["limits"][0]
    amount = totals[mode]
    assert 0 <= amount <= totals["full"]
    for ident, t in spec["seeds"][:amount]:
        assert t in d.index.defs
        assert ident in d.open
        assert t in d.open[ident].choices and t not in inv[ident]
        inv[ident].append(t)
    # Retain even rejected and unselected sites in the original reservation.
    chosen = [
        fp_policy.Selection(t.site, tuple(inv[k]), reason="source") for k, t in d.open.items()
    ]
    seeds = [(r.call.site, r.targets, r.reason) for r in chosen]
    source = fp_policy.PlannedSeed(
        d.index,
        chosen,
        limit=LIMIT,
        fallback=True,
        skip_unbound=True,
        reflective_cues=getattr(d, "cues", None),
    )
    controls = tuple(Q(h, K(k), p, tuple(ms)) for h, k, p, ms in spec["queries"])
    assert [amount, *spec["limits"][1:]] == [
        sum(len(t) for _, t, r in seeds),
        len(controls),
        sum(len(q.members) for q in controls),
    ]
    return source, seeds, controls


def directory(root, u, mode):
    if mode == "library" and u in DEV:
        saved = read(fp_policy.LOCK)[str(u)]["directory"]
        d = fp_policy.Directory(root, (), dict(saved, full=saved["production"]))
        assert d.index.digest == d.prod.digest == saved["production"]
        return d
    return bind_input(S, u, mode)


def build(u, mode, label, links, *, include9=True):
    assert u in IDS and mode in ("library", "full") and label in ARMS
    root = inputs(S, u, mode)
    arm = DRIVER.get(label, label)
    schedule = prepared(u, PORTFOLIO.get(label, label), links, include9=include9)
    expanded = prepared(u, "Scan", links, include9=include9) if label == "OpenScan" else {}
    extras = tuple(q for qs in expanded.values() for q in qs)
    assert bool(extras) == (label == "OpenScan")
    count = cost(schedule)
    if label in ("B", "U"):
        assert not schedule
        cfg, seed, advisor, meta = fp_matrix.controls(label)
        assert cfg.pointer.fixpoint is None
        meta.update(selection=[], queries=[], ballots={}, native_roles={}, stage_one=False)
    else:
        d = directory(root, u, mode)
        policy = "P0" if arm == ALLOCATE else arm
        fresh = policy in ("P0", "C0")
        rows, votes = ([], {}) if fresh else tasks(S, u, True)
        cfg, seed, advisor, meta = fp_policy.build(
            d, policy, rows, votes, library=mode == "library"
        )
        plan = cfg.pointer.fixpoint
        if fresh:
            assert not plan.queries and not meta["ballots"]
        ordinary = plan.queries
        if arm == ALLOCATE:
            seed, selected, ordinary = selection(d, u, mode)
            meta.update(selection=selected, selection_sha256=digest(selected))
        s3 = [
            sum(len(t) for _, t, r in meta["selection"]),
            len(ordinary),
            sum(len(q.members) for q in ordinary),
        ]
        meta.update(legacy_quota=s3, legacy_digest=digest(annotate(ordinary)))
        scan = label in EXHAUSTIVE
        if scan:
            ordinary = tuple(q for q in ordinary if q.kind is not K.PROPERTY)
        asks = ordinary + tuple(q for qs in schedule.values() for q in qs)
        if label == "NoV":
            assert not asks
        enabled = label != "NoV"
        final = replace(
            plan,
            stage_one=enabled,
            independent_stages=True,
            package_classes=enabled,
            decorated_seeds=True,
            positive_events=enabled,
            conditional_events=enabled,
            contributed_descriptors=enabled,
            demand_property_calls=enabled,
            operator_checks=64 if enabled else 0,
            enumerate_property_calls=scan,
            queries=asks,
            open_expansion=extras,
            enumerate_alias_uses=scan,
        )
        cfg = replace(cfg, pointer=replace(cfg.pointer, fixpoint=final))
        packed = annotate(asks)
        meta.update(
            stage_one=enabled,
            queries=packed,
            queries_sha256=digest(packed),
            legacy_used=len(ordinary),
            offered_kind=Counter(x[1] for x in packed),
        )
        assert final.split_provenance and cfg.enable_local_refine
    pointer = replace(
        cfg.pointer,
        external_library_callers=mode == "library",
        separate_decorator_returns=True,
        literal_methodcaller=True,
        expand_starred_generators=True,
        batch_additive_backfills=True,
        enforce_slice_bounds=True,
    )
    cap = 0 if label == "B" else LIMIT
    cfg = replace(
        cfg,
        pointer=pointer,
        max_slice_stmts=STMT_LIMIT,
        max_slice_funcs=FUNCS,
        max_refinement_queries=cap,
    )
    meta.update(
        label=label,
        mode=mode,
        policy=arm,
        slice_limit=[FUNCS, STMT_LIMIT],
        refinement_cap=cap,
        exhaustive_property=label in EXHAUSTIVE,
        auxiliary=count,
        expanded=cost(expanded),
        expanded_queries=annotate(extras),
        expanded_queries_sha256=digest(annotate(extras)),
        expanded_offers=sum(n[1] for n in cost(expanded).values()),
        witness_offers=sum(n[1] for n in count.values()),
        legacy_model=arm not in ("B", "U", "P0", "C0", "Allocate"),
    )
    return root, cfg, seed, advisor, meta
