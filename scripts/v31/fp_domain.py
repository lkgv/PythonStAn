"""Isolated architectural ablation. Never imported by the analyzer.

The two executions share the entire pre-seed solve and trusted admission path.
Only after collecting the same gate decisions do we rebuild all slots with the
one-layer join. Run each treatment in a single-purpose, single-threaded process
and compare the receipt digests before inspecting any dynamic observations.
"""
from __future__ import annotations

import hashlib
import json
import threading
from contextlib import contextmanager
from unittest.mock import patch

from pythonstan.tcb_core import orchestrator
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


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


def _single_layer_entries(frames):
    """Keep possible external executions, projected onto the only surviving layer."""
    external = frames.external
    if not external:
        return
    previous = frames.reset
    frames.external = frozenset()

    def reset():
        previous()
        frames.clean.update(external)

    frames.reset = reset


def collapse(s, accepted):
    """Project base assumptions and every subsequent join, then rebuild the worklist."""
    original = s._join_into

    def one_layer(slot, value):
        if value.omega_open or value.v_heur:
            value = Value(v_exact=value.all_known_atoms())
        original(slot, value)

    # Gate receipts may have been installed on the open peer only. They belong
    # to the same lexical anchor in the single, shared frame.
    for slot, hint in accepted:
        if (hint, None) not in s._base_facts.get(slot, ()):
            s.add_base_fact(slot, hint)
    _single_layer_entries(s._frames)
    s._join_into = one_layer
    s._context_selector.provenance = lambda *unused: 0
    s._open = lambda *unused, **ignored: Value.bottom()
    s._publication = None
    s._worklist.clear()
    s._in_queue.clear()
    s._rederive(tuple(ids.SlotId(i) for i in range(s._intern.slot_count())))


class Treatment:
    def __init__(self, merged):
        self.merged = merged
        self.s = None
        self.attempts = []
        self.admitted = []
        self.before = {}
        self.unified = False

    def apply(self, original, session, injector, metrics):
        if self.s is not None:
            raise RuntimeError("Invalid repeated proposal boundary")
        s = self.s = session.pt_solver
        native = s.add_open_proposal
        accepted = []

        def track(slot, hint, first_formal=None):
            key = s._intern.get_slot(slot)
            tag = (key.kind.value, key.owner_id, key.key_label,
                   [atom(s, ident) for ident in sorted(hint.v_heur)])
            self.attempts.append(tag)
            applied = native(slot, hint, first_formal)
            if applied:
                self.admitted.append(tag)
                accepted.append((slot, hint))
            return applied

        with patch.object(s, "add_open_proposal", track):
            count = original(session, injector, metrics)
        assert count == len(accepted)
        self.before = inventory(s)
        if self.merged:
            collapse(s, accepted)
            self.unified = True
            # A full rederivation is also required when all proposals abstain.
            return True
        return count

    def receipt(self, output):
        s = output.pt_solver
        if self.s is not None and s is not self.s:
            raise ValueError("Unrelated analysis session")
        final = inventory(s)
        if self.merged:
            assert self.unified
            assert final["heuristic"] == final["unresolved"] == final["speculative"] == 0
        return dict(
            merged=self.merged, attempts=len(self.attempts), inserted=len(self.admitted),
            incoming=digest(self.attempts), support=digest(self.admitted),
            before=self.before, final=final,
        )


@contextmanager
def domain(merged=False):
    if not __debug__ or threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Run this ablation in a dedicated interpreter, with assertions")
    treatment = Treatment(merged)
    original = orchestrator._seed

    def record(session, injector, metrics):
        return treatment.apply(original, session, injector, metrics)

    with patch.object(orchestrator, "_seed", record):
        yield treatment


def compare(left, right):
    a, b = left["domain"], right["domain"]
    assert not a["merged"] and b["merged"]
    assert {k: a[k] for k in a if k not in ("merged", "final")} == {
        k: b[k] for k in b if k not in ("merged", "final")
    }
    for field in ("selection_sha256", "roles_sha256", "queries_sha256"):
        assert left[field] == right[field]
