"""Unchanged identities and comparison operations from the reference."""

from __future__ import annotations

import hashlib
import json

from pythonstan.tcb_core.lattice import intern_table as ids


def digest(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def atom(s, index):
    a = s._intern.get_atom(ids.AtomId(index))
    receiver = None if a.receiver_atom is None else atom(s, a.receiver_atom)
    return a.kind.value, a.qualname, a.alloc_stmt_id, receiver


def inventory(s):
    return dict(
        slots=len(s._vals),
        exact=sum(len(v.v_exact) for v in s._vals.values()),
        heuristic=sum(len(v.v_heur) for v in s._vals.values()),
        unresolved=sum(len(v.omega_open) for v in s._vals.values()),
        speculative=len(s._frames.active),
    )


def compare(left, right):
    a, b = left["domain"], right["domain"]
    assert not a["merged"] and b["merged"]
    assert {k: a[k] for k in a if k not in ("merged", "final")} == {
        k: b[k] for k in b if k not in ("merged", "final")
    }
    for field in ("selection_sha256", "roles_sha256", "queries_sha256"):
        assert left[field] == right[field]
