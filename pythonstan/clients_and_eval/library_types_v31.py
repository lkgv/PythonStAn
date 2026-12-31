"""Withdraw caller-coverage claims on arguments of an open library.

Use the same lexical surface as the negative-reachability client. A known
argument type remains useful positive evidence. An outside caller can pass
other values, including a receiver via an unbound call on a class attribute.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import TypeAlias

from pythonstan.clients_and_eval.library_reachability_v31 import exposure
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    TypeInferenceClient,
    _param_names,
)
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.orchestrator import SessionOutput
from pythonstan.tcb_core.protocols import SymbolIndexView

Coordinate: TypeAlias = tuple[str, str, str]


def exposed_formals(symbols: SymbolIndexView) -> frozenset[Coordinate]:
    """Include a named definition behind any number of addressable classes."""
    units = {i: symbols.get_scope_unit(i) for i in symbols.scope_ids_in_project()}
    names = set()
    for unit in units.values():
        if unit.kind is not ir.ScopeKind.FUNCTION or not exposure(units, unit):
            continue
        mod = unit.module_qualname
        local = unit.qualname.removeprefix(mod + ".")
        names.update((mod, local, arg) for arg in _param_names(unit))
    return frozenset(names)


@dataclass(frozen=True, slots=True)
class LibraryTypes:
    records: tuple[NormalizedTypeRecord, ...]
    external: frozenset[Coordinate]
    withdrawn: frozenset[Coordinate]


def open_formals(
    records: Iterable[NormalizedTypeRecord], external: frozenset[Coordinate]
) -> LibraryTypes:
    """Widen boundary flags only. Never insert labels, sites, bindings or values."""
    rows, changed = [], set()
    for row in records:
        key = row.module, row.lexical_scope, row.var_location
        if key in external and not row.has_open_boundary:
            row = replace(row, has_open_boundary=True)
            changed.add(key)
        rows.append(row)
    return LibraryTypes(tuple(rows), external, frozenset(changed))


def assess_library_types(output: SessionOutput) -> LibraryTypes:
    """Assess directly nameable formals on one current solver publication.

    Escaped nested functions, reflective discovery, and arbitrary monkey
    patching require further assumptions. This view does not infer absence,
    follow external values transitively, or certify returned values.
    """
    publication = output.pt_solver.settled_publication()
    if publication is None:
        raise ValueError("Library analysis requires a settled publication")
    records = TypeInferenceClient().extract_project_types(output, current=True)
    result = open_formals(records, exposed_formals(output.sym_index))
    if output.pt_solver.settled_publication() is not publication:
        raise ValueError("The publication changed during library analysis")
    return result
