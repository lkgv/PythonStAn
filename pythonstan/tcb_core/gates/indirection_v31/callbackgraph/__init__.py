"""Bounded source-only callback transfers. Positive structural hypotheses only.

This package takes a masked witness World as its only source input. A query
can restrict returned statements. Discovery, native binding and proof checking
are identical with and without that projection.
"""

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.callbackgraph.callback_release import (
    Released as Scanner,
)

__all__ = ("Scanner", "scan", "replay")


def scan(world, focus=None):
    return Scanner(world).scan(focus)


def replay(world, row):
    """Require exact membership after reconstruction, including every gap."""
    if native.reason(world, row) or not native.signed_target(row):
        return False
    return row in scan(world, frozenset({row.statement}))
