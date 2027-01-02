"""Conditional subscription → callback → decorator → class dispatch.

Closure activation and dynamic class construction remain positive-only.
Count competing physical paths even when they converge on one address.
"""

from __future__ import annotations

from pythonstan.tcb_core.gates.indirection_v31 import capture
from pythonstan.tcb_core.gates.indirection_v31.class_install import dispatch
from pythonstan.tcb_core.gates.indirection_v31.registry_table import Scanner
from pythonstan.tcb_core.gates.indirection_v31.subscribers import Subscribers

STEPS = 96
PATHS = 4096


def _rows(sub):
    ss = sub.ss
    for activation in sub.activate():
        yield activation.event(ss, "subscriber.delivery")
        for linked in sub.successors(activation):
            yield linked.event(ss, "subscriber.actual")
            for closure in capture.wrappers(ss, linked):
                yield closure.event(ss, "subscriber.decoration")
                for record in capture.creators(ss, closure):
                    yield record[0].event(ss, "subscriber.construction")
                    yield from dispatch(ss, *record)


class Routes:
    def __init__(self, world):
        self.ss = Scanner(world)
        self.stats = self.ss.stats

    def scan(self, focus=None):
        best = {}
        trials = self.stats["native_trials"]
        for n, row in enumerate(_rows(Subscribers(self.ss))):
            if n >= PATHS:
                self.stats["enumeration_limit"] += 1
                break
            self.stats["candidate_paths"] += 1
            if len(row.path) > STEPS:
                self.stats["path_limit"] += 1
                continue
            self.stats["count_" + row.family] += 1
            if focus is not None and row.statement not in focus:
                continue
            k = row.statement, row.target
            rank = len(row.gaps), len(row.path), row.path
            if k not in best or rank < best[k][0]:
                best[k] = rank, row
        self.stats["native_binds"] += self.stats["native_trials"] - trials
        self.stats["rows"] = len(best)
        return tuple(best[z][1] for z in sorted(best))
