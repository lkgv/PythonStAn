"""Measure the two levels of proof search separately in the offline verifier study."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
from time import process_time_ns
from unittest.mock import patch

from pythonstan.tcb_core.gates import property_call_v31 as properties
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from scripts.v31 import s3_solve
from scripts.v31.fp_prepare import use


def location(exc):
    """Unambiguous location in the signed tree, without data or absolute paths."""
    tb, where = exc.__traceback__, "unknown"
    while tb is not None:
        fn = tb.tb_frame.f_code
        if fn.co_name != "require":
            module = tb.tb_frame.f_globals["__name__"].rsplit(".", 1)[-1]
            where = f"{module}.{fn.co_name}@{tb.tb_lineno}"
        tb = tb.tb_next
    return where


def positive(solver, rec):
    w = rec.write
    assert not w.narrow and not w.use_only and not rec.removed and w.inputs_current(solver)
    assert w.uses and all(not v.v_heur for _, v in w.inputs)
    return len(solver.get_slot_val(w.slot).omega_open)


def openness(out, sites):
    solver = out.pt_solver
    assert solver.settled_publication() is not None
    by_id = {d["stmt"]: d for d in sites}
    rows = []
    for rec in solver.contracts.owned.values():
        w = rec.write
        if not w.open_dispatch:
            continue
        producers = positive(solver, rec)
        for link in w.uses:
            observed = by_id[link.site]
            ports = len(solver.get_slot_val(link.anchor).omega_open)
            assert producers and ports and not observed["closed"] and not observed["mono"]
            rows.append([link.site, w.family, producers, ports, len(w.inputs), bool(w.entry),
                         len(w.prerequisites)])
    return sorted(rows)


@contextmanager
def capture(base, name, target):
    timings, events, certificates = Counter(), Counter(), []
    verify = properties._verify
    project = s3_solve.measure

    def check(ctx, unit, call, matching, label, attr):
        mode = "stage1" if matching is None else ("directed" if matching else "enumerated")
        start = process_time_ns()
        try:
            result = verify(ctx, unit, call, matching, label, attr)
        except Refused as exc:
            timings[mode] += process_time_ns() - start
            events[mode, call.stmt_id, "refused", location(exc)] += 1
            raise
        timings[mode] += process_time_ns() - start
        events[mode, call.stmt_id, "verified", result.family] += 1
        return result

    def measure(out, edges, **kwargs):
        result = project(out, edges, **kwargs)
        certificates.extend(openness(out, result["sites"]))
        return result

    with patch.object(properties, "_verify", check), patch.object(s3_solve, "measure", measure):
        yield
    sheet = dict(cell=name, file=sha256(target.read_bytes()).hexdigest(),
                 cpu_ns=dict(timings), events=[[*key, n] for key, n in sorted(events.items())],
                 positive=certificates)
    use(base / "s6c_search" / (name.replace(":", "_") + ".json"), sheet)
