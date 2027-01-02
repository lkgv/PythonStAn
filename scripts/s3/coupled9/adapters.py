"""Bind the historical S2R source identities and retain Study A obligations.

The old experiment launchers are not imported. These read-only adapters are
the unchanged functions and type client from their respective studies.
"""

from __future__ import annotations

import ast
from dataclasses import replace

from scripts.v31 import type_audit
from scripts.v31.fp_directory import restore
from scripts.v31.s3_directory import get
from scripts.v31.s3_sources import PANEL


def identity(call):
    h = call.host
    return (
        call.site,
        h.module,
        h.owner,
        h.name,
        call.kind,
        call.requested,
        call.receiver,
        call.extended,
        ast.dump(call.node, include_attributes=True),
    )


def bind(directory):
    """The original library menu, weights, priority, symbol and location must agree."""
    before = directory.snapshot()
    previous = directory.open
    current = {}
    for ticket in restore(directory.index, before):
        old = previous[ticket.ident]
        assert identity(old.site) == identity(ticket.site)
        assert old == replace(ticket, site=old.site)
        assert ticket.site is directory.index.calls[old.key]
        assert ticket.ident not in current
        current[ticket.ident] = ticket
    assert list(previous) == list(current)
    directory.open = current
    assert directory.snapshot() == before
    return directory


def prepared(base, uid, mode="library"):
    d = get(base, uid, mode)
    if uid in PANEL and mode == "full":
        d = bind(d)
    assert all(t.site is d.index.calls[t.key] for t in d.open.values())
    return d


class StudyLookup(type_audit.MeasuredLookup):
    def record(self, scope, name, value, incomplete=False):
        if (scope.scope_id, name) not in self.open_keys:
            return super().record(scope, name, value, incomplete)
        row = type_audit._TypeLookup.record(self, scope, name, value, incomplete)
        assert row.has_open_boundary
        closed = self.solved and self.output.pt_solver.is_all_callers_closed(scope.scope_id)
        prior = bool(incomplete or value.omega_open or (not row.inferred_types and not closed))
        self.original.append(replace(row, has_open_boundary=prior))
        self._count(row, prior)
        if not prior:
            self.changes.append(
                dict(
                    site=(row.module, row.lexical_scope, row.var_location),
                    heuristic=value.relies_on_heuristic(),
                    formal=name in type_audit._param_names(scope) and not closed,
                    obligation=True,
                    exact_atoms=len(value.v_exact),
                    heuristic_atoms=len(value.v_heur),
                    ports=len(value.omega_open),
                )
            )
        return row
