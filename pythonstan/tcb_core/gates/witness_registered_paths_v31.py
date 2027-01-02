"""Bounded, revision-local positive witnesses with a shared interference index."""

from __future__ import annotations

from time import process_time_ns

from pythonstan.tcb_core.gates.witness_class_alias_v31 import AliasProof, AliasReader
from pythonstan.tcb_core.gates.witness_registry_v31 import Registry
from pythonstan.tcb_core.gates.witness_tuple_registry_v31 import Proof as TupleProof, TupleReader


class Reader(TupleReader, AliasReader):
    """Unify read-only predicates over the same immutable solver snapshot."""


def supplement(ctx, table):
    if ctx.s._budget_exhausted:
        return
    start = process_time_ns()
    registry = Registry(table, Reader(ctx))
    registry.run()
    checkpoint = process_time_ns()
    table.count["registry_cpu_ns"] = checkpoint - start
    TupleProof(registry).run()
    next_start = process_time_ns()
    table.count["tuple_cpu_ns"] = next_start - checkpoint
    AliasProof(registry).run()
    table.count["alias_cpu_ns"] = process_time_ns() - next_start
