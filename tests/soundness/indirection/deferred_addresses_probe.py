"""Check stable native direction IDs under unrelated module insertions."""

from tests.soundness.indirection.deferred_examples import BASE, USERS, world

from pythonstan.tcb_core.gates.indirection_v31.deferred_routes import audit, project


def sample(extra):
    w = world(BASE + USERS, extra)
    panel = project(w)
    rows, counts = audit(w, panel)
    assert len(rows) == counts["addressable"] == len(panel.rows) > 0
    return w, rows
