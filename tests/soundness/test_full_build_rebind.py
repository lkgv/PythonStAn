"""S2R adapter restores identity only when the full AST expression is identical."""
from types import SimpleNamespace

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.investigate_v31 import Ticket
from pythonstan.untrusted_llm.planned_seed import PlannedSeed, Selection
from scripts.s3.launch import bind


def trees(tmp_path, expr="x.run(1)"):
    short, whole = tmp_path / "library", tmp_path / "full"
    for path, site in ((short, "x.run(1)"), (whole, expr)):
        path.mkdir()
        (path / "example.py").write_text(f"def body(x): return {site}\n")
    (whole / "test_extra.py").write_text("def body(x): return x.run(1)\n")
    return Lens(short, non_test=False), Lens(whole, non_test=False)


def fixture(small, big):
    call, = small.calls.values()
    ticket = Ticket(call, ("example.A.run", "example.B.run"), ("example.C.run",), (2, 2))
    obj = SimpleNamespace(open={ticket.ident: ticket}, index=big)

    def snapshot():
        return dict(full=big.digest, production=small.digest,
                    rows=[dict(key=k, choices=v.choices, weights=v.weights, extras=v.extras)
                          for k, v in obj.open.items()])

    obj.snapshot = snapshot
    return obj


def test_two_parsers_rebind_only_the_call(tmp_path):
    small, big = trees(tmp_path)
    data = fixture(small, big)
    before = data.snapshot()
    old, = data.open.values()
    assert old.site is not big.calls[old.key]
    with pytest.raises(ValueError, match="Foreign source snapshot"):
        PlannedSeed(big, [Selection(old.site, ())])
    bind(data)
    new, = data.open.values()
    assert new.site is big.calls[old.key] and new.ident == old.ident
    assert new.site.host.module == "example"
    assert data.snapshot() == before
    assert len(PlannedSeed(big, [Selection(new.site, ())]).plan) == 1


@pytest.mark.parametrize("changed", ["x.run(2)", "x.fun(1)", "y.run(1)", "x.run(11)"])
def test_matching_coordinate_does_not_authorize_a_changed_call(tmp_path, changed):
    small, big = trees(tmp_path, changed)
    data = fixture(small, big)
    old = data.open
    with pytest.raises(AssertionError):
        bind(data)
    assert data.open is old
