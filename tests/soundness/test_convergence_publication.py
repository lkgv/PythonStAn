"""Only existing exact callees at the very same closed source site dominate."""
from collections import Counter
from types import SimpleNamespace

import pytest

from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver
from pythonstan.tcb_core.gates.witness_publication_v31 import publishable
from pythonstan.tcb_core.gates.witness_table_v31 import Event


@pytest.mark.parametrize("closed", [True, False])
@pytest.mark.parametrize("physical", [True, False])
@pytest.mark.parametrize("target", ["mod.A.f", "mod.B.f"])
@pytest.mark.parametrize("location", [1, 2])
def test_provenance_dominance_requires_target_and_site(closed, physical, target, location):
    facts = SimpleNamespace(closed={1} if closed else set(), exact={(location, target)})
    table = SimpleNamespace(
        world=SimpleNamespace(units={11: SimpleNamespace(qualname="mod.A.f")}),
        events={},
        count=Counter(),
    )
    ident = 6 if physical else None
    proof = Origin(ident, ident, None, ())
    ev = Event(1, 7, 11, "method", Receiver("mod.A", ident), proof)
    table.events[1, 11] = ev
    redundant = not physical and closed and target == "mod.A.f" and location == 1
    assert list(publishable(table, facts)) == ([] if redundant else [ev])
    assert table.count["redundant_closed_events"] == int(redundant)
    assert table.events == {(1, 11): ev}
