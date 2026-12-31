"""Independent production observations of call, exposure and scheduling settings."""
from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from pythonstan.tcb_core.options import PointerAnalysisOptions

if TYPE_CHECKING:
    from pythonstan.tcb_core.orchestrator import SessionOutput

_CONSUME = """def keep(value): return value
def forward(*args): return args
def relay():
    items = (1, 2)
    return forward(*(keep(item) for item in items))
result = relay()
"""
_INVOKE = """from operator import methodcaller as invoke
class Reader:
    def read(self): return 19
def relay():
    port = Reader()
    return invoke('read')(port)
result = relay()
"""


def _calls(caller: str, target: str, output: SessionOutput) -> tuple[int, ...]:
    return tuple(sorted(
        edge.callsite_line for edge in output.pt_solver.call_edges()
        if edge.caller_scope == caller and edge.callee_qualname == target and edge.provenance == "Exact"
    ))

_EXPOSE = """def relay(x): return x
result = relay(7)
"""
_ADDITIONS = """def keep(x): return x
def choose(x):
    first = keep(x + 1)
    return keep(1 + 2)
result = choose(1)
"""
_OVERSIZE = """def keep(x): return x
def choose(x):
    return keep(x + 1)
result = choose(1)
"""
_LABELS = """def label(x):
    def mark(fn):
        return fn
    return mark
@label('a')
def red(): return 1
@label('b')
def blue(): return 2
def entry():
    return red()
"""


def _exposed(out: SessionOutput):
    solver = out.pt_solver
    return tuple(sorted(solver._scopes[sid].qualname for sid in solver.open_library_scopes))


def _rounds(out: SessionOutput):
    rounds = tuple((dict(e.counters)["rounds"], dict(e.counters)["facts"])
                   for e in out.telemetry_events if e.event_name == "additive_rounds")
    if out.pt_solver.settled_publication() is None:
        return None
    return len(out.backfill_records), rounds


def _oversize(out: SessionOutput):
    skipped = {dict(e.counters)["site"] for e in out.telemetry_events if e.event_name == "oversize_root"}
    refined = set(out.refined_queries.keys()) | set(out.call_target_refinements.keys())
    if not skipped.isdisjoint(refined):
        return None
    return len(refined), len(skipped)


def native_probes(probe):
    yield probe(
        "expand_starred_generators", _CONSUME, (False, True),
        partial(_calls, "sample.relay.<locals>.<genexpr>", "sample.keep"),
        ((), (5,)),
    )
    yield probe(
        "literal_methodcaller", _INVOKE, (False, True),
        partial(_calls, "sample.relay", "sample.Reader.read"),
        ((), (6,)),
    )
    yield probe(
        "external_library_callers", _EXPOSE, (False, True), _exposed, ((), ("sample.relay",)),
    )
    yield probe(
        "include_private_library_callers", "def _unused(x): return x\n", (False, True),
        _exposed, ((), ("sample._unused",)),
        settings=PointerAnalysisOptions(external_library_callers=True),
    )
    yield probe(
        "batch_additive_backfills", _ADDITIONS, (False, True), _rounds,
        ((1, ()), (1, ((1, 1),))), backfill=True,
    )
    yield probe(
        "enforce_slice_bounds", _OVERSIZE, (False, True), _oversize,
        ((2, 0), (0, 2)), backfill=True, max_slice_stmts=1,
    )
    yield probe(
        "separate_decorator_returns", _LABELS, (False, True),
        partial(_calls, "sample.entry", "sample.blue"),
        ((10,), ()),
    )
