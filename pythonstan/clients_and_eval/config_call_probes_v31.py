"""Independent native call observations for the two opt-in transfer rules."""
from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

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
