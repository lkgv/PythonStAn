"""Rebuild the coupled policy from an existing lock. No reference or network imports."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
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


@contextmanager
def trace(phases):
    original = AdmittedContracts.propagate

    def propagate(checker):
        n = original(checker)
        s = checker.ctx.s
        if s.settled_publication() is not None:
            phases.append(dict(property=phase(s), finite=stage(checker)))
        return n

    with patch.object(AdmittedContracts, "propagate", propagate):
        yield
