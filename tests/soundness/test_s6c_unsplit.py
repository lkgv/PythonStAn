"""Unsplit arguments still require a real, live caller at the source site."""
from dataclasses import replace

import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q
from tests.soundness.test_initialized_member import ONE, observed
from tests.soundness.test_property_call import TARGET, position
from tests.soundness.test_s2r_property import solve
from tests.soundness.test_s6c_arguments import FORMAL, WRAP


def plain_run(tmp_path, source, name):
    q = Q(f"example.{name}", K.PROPERTY, ".".join(map(str, position(source))), (TARGET,))
    out, _ = solve(tmp_path, source, plan=replace(ONE, queries=(q,), split_provenance=False))
    return out


@pytest.mark.parametrize("src,owner", [(FORMAL, "play"), (WRAP, "Cabinet.listen")])
def test_unversioned_edge_is_a_lifetime_dependency(tmp_path, src, owner):
    out = plain_run(tmp_path, src, owner)
    (cid, _), = observed(out)
    s = out.pt_solver
    w = s.contracts.owned[cid].write
    assert w.open_dispatch and w.frame_current(s)
    (uid, bit, site), = w.prerequisites
    assert bit == -1 and uid not in s._frames.scopes
    calls = s._calls_by_stmt.pop(site)
    try:
        assert not w.frame_current(s) and cid in s.contracts.expired(s)
    finally:
        s._calls_by_stmt[site] = calls
    assert w.frame_current(s)
    s._frames.external = s._frames.external | {uid}
    assert not w.frame_current(s)


@pytest.mark.parametrize("text", [
    "", "play(missing)", "play(wrong=Cabinet())", "play(*items)", "play(Cabinet(), Cabinet())",
])
def test_unversioned_formal_cannot_self_authenticate(tmp_path, text):
    assert not observed(plain_run(tmp_path, FORMAL.replace("play(Cabinet())", text), "play"))
