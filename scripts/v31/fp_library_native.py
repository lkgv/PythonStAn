"""Blind paired external-caller experiment. Run a single library and arm in a fresh process."""
from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace
from functools import partial

from pythonstan.clients_and_eval.library_types_v31 import assess_library_types
from pythonstan.tcb_core.global_base.library_boundary import addressable
from pythonstan.tcb_core.lattice.intern_table import OpenPortKind, SlotDescriptor, SlotKind
from scripts.v31.fp_callable_trial import project
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_library import library
from scripts.v31.fp_matrix import COLLAPSED, MAIN, calculate, controls
from scripts.v31.fp_pairs import check
from scripts.v31.fp_policy import dev_config
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, write


def _audit_slots(s, unit, sid, audit, merged, enabled):
    for name in s._parameters(unit.param_sig):
        # The query may use a CELL slot for captured arguments.
        cell = dict((*unit.cell_bindings, *unit.free_bindings)).get(name)
        desc = (SlotDescriptor(SlotKind.CELL, cell, "") if cell is not None else
                SlotDescriptor(SlotKind.PARAM, sid, name))
        slot = s._intern._slot_map.get(desc)
        audit["parameters"] += 1
        if slot is None:
            assert not enabled
            audit["unused"] += 1
            continue
        value = s.get_slot_val(slot)
        audit["open_parameter"] += bool(value.omega_open)
        audit["with_exact"] += bool(value.v_exact)
        audit["with_heur"] += bool(value.v_heur)
        audit["open_clean"] += sid in s._frames.clean and bool(s._slot(slot).omega_open)
        if merged:
            assert not value.omega_open and not value.v_heur
        elif enabled:
            ports = (s._intern.get_port(p) for p in value.omega_open)
            assert any(p.kind is OpenPortKind.EXTERNAL_CALLER and p.site_stmt_id == -2 - sid and
                       p.target_atom is None for p in ports), (sid, name)


def _audit_callers(s, candidates, selected, audit, enabled, merged):
    for sid in sorted(candidates):
        unit = s._scopes[sid]
        audit["nameable"] += 1
        audit["declared_external"] += sid in selected
        audit["escaped"] += sid in s._caller_closure._escaped
        audit["split"] += sid in s._frames.scopes
        audit["separate_input"] += sid in s._frames.external
        audit["mixed"] += sid in s._frames.active and sid in s._frames.clean
        if enabled and sid in selected:
            assert sid in s._caller_closure._escaped and not s.is_all_callers_closed(sid)
        if unit.param_sig is None:
            continue
        _audit_slots(s, unit, sid, audit, merged, enabled and sid in selected)


def _surfaces(s):
    candidates = addressable(s._scopes, True)
    selected = s.open_library_scopes
    enabled = s._options.external_library_callers
    assert selected <= candidates
    if not enabled or s._options.include_private_library_callers:
        assert selected == (candidates if enabled else frozenset())
    for sid in candidates - selected if enabled else ():
        name = s._scopes[sid].qualname.rsplit(".", 1)[-1]
        assert name.startswith("_") and not (name.startswith("__") and name.endswith("__"))
    return candidates, selected, enabled


def observe(out, edges, *, merged=False):
    s = out.pt_solver
    publication = s.settled_publication()
    assert publication is not None
    result = project(out, edges)
    candidates, selected, enabled = _surfaces(s)
    required = selected & s._frames.scopes
    if merged:
        assert not s._frames.external and not s._frames.active
        assert required <= s._frames.clean
    else:
        assert s._frames.external == required
        assert required <= s._frames.active
    audit = Counter()
    if enabled:
        audit["private_omitted"] = len(candidates - selected)
    _audit_callers(s, candidates, selected, audit, enabled, merged)
    types = assess_library_types(out)
    audit["coordinates"] = len(types.external)
    audit["posthoc_type_withdrawals"] = len(types.withdrawn)
    for policy in ("convention", "inclusive"):
        cases = result["policies"]
        audit["posthoc_reach_" + policy] = sum(
            cases["closed"][q] != verdict for q, verdict in cases[policy].items()
        )
    assert publication is s.settled_publication()
    result["exposure"] = dict(audit)
    result["entry_policy"] = s._options.entry_point_discovery.name
    return result


def run(arm, uid, experiment="native"):
    if uid not in DEV or arm not in MAIN or experiment not in ("native", "reference"):
        raise ValueError((arm, uid, experiment))
    path = WORK / ("external_" + experiment) / "library" / arm / f"{uid}.json"
    if path.exists():
        raise FileExistsError(path)
    root = MASK / str(uid)
    require_tree(uid, root)
    root = library(uid, root)
    cfg, seed, advisor, meta = (controls(arm) if arm in MAIN[:2] else dev_config(uid, arm, root, "library"))
    enabled = experiment == "native"
    cfg = replace(cfg, pointer=replace(cfg.pointer, external_library_callers=enabled))
    probe = partial(observe, merged=arm in COLLAPSED)
    raw = calculate(root, uid, arm, (cfg, seed, advisor, meta), project=probe)
    check(raw)
    result = raw["projection"]
    assert result["policies"]["closed"] == raw["reach"]["after"]
    for step in ("before", "after"):
        assert raw["reach"][step].items() <= result["functions"][step].items()
    raw["library_study"] = experiment
    write(path, raw)
    stats = result["exposure"]
    print(uid, arm, experiment, raw["solver_s"], stats["nameable"], stats["parameters"],
          stats["open_parameter"], stats["posthoc_type_withdrawals"],
          stats["posthoc_reach_inclusive"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("CPython 3.12 with assertions required")
    run(sys.argv[1], int(sys.argv[2]), *sys.argv[3:])
