"""Independently disable verification, test direct, inherited and cached positive proofs."""
from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q, FixpointPlan
from tests.soundness.test_property_call import HOST, TARGET, SOURCE, position, report, run

BASE = """class Speaker:
    def tune(self, channel):
        return channel

class Cabinet:
    def __init__(self):
        self._part = Speaker()
    @property
    def part(self):
        return self._part
    def listen(self):
        self.power = True
        return self.part.tune(5)

Cabinet().listen()
"""
DIRECT = BASE.replace("self.part.tune", "self._part.tune")
CACHED = "from functools import cached_property\n" + BASE.replace("@property", "@cached_property")
QUALIFIED = "import functools\n" + BASE.replace("@property", "@functools.cached_property")
ONE = FixpointPlan(independent_stages=True)
OFF = replace(ONE, stage_one=False)


def ask(src, target=TARGET):
    return replace(ONE, queries=(Q(HOST, K.PROPERTY, ".".join(map(str, position(src))), (target,)),))


def observed(out):
    solver = out.pt_solver
    return [(w.ident, w.write.family) for w in solver.contracts.owned.values()
            if w.write.family.endswith("Invocation")]


@pytest.mark.parametrize("local", (False, True))
@pytest.mark.parametrize("source,kind", [(BASE, "Property"), (DIRECT, "Field")])
def test_single_constructor(tmp_path, local, source, kind):
    before = run(tmp_path, source, local, OFF)
    assert not observed(before)
    after = run(tmp_path, source, local, ONE)
    expected = (HOST, TARGET, position(source)[0])
    raw, client, links = report(after)
    assert expected in raw & client
    if expected not in set.intersection(*report(before)[:2]):
        cert, family = observed(after)[0]
        assert family == "Structural" + kind + "Invocation"
        assert any(c == cert for c, *_ in links)
        after.pt_solver.invalidate_certificate(cert)
        assert not observed(after)


@pytest.mark.parametrize("local", (False, True))
@pytest.mark.parametrize("source,kind", [(CACHED, "Cached"), (QUALIFIED, "Cached"), (SOURCE, "Property")])
def test_nonlocal_request(tmp_path, local, source, kind):
    expected = (HOST, TARGET, position(source)[0])
    first = run(tmp_path, source, local, ONE)
    assert not observed(first)
    after = run(tmp_path, source, local, ask(source))
    raw, client, links = report(after)
    assert expected in raw & client
    (cert, family), = observed(after)
    assert family == "Requested" + kind + "Invocation"
    assert any(c == cert for c, *_ in links)
    assert not after.pt_solver.contracts.owned[cert].write.narrow
    after.pt_solver.invalidate_certificate(cert)
    assert not observed(after)
    assert report(after)[:2] == report(first)[:2]


@pytest.mark.parametrize("source", [
    CACHED.replace("from functools", "from impostor"),
    CACHED.replace("class Speaker", "cached_property = custom\nclass Speaker"),
    CACHED.replace("return self._part", "return transform(self._part)"),
    CACHED.replace("class Cabinet:", "class Cabinet:\n    cached_property = anything"),
    CACHED.replace("self.power = True", "self.part = substitute"),
    CACHED.replace("self.power = True", "del self.part"),
    CACHED.replace("self.power = True", "self.__dict__['part'] = other"),
    CACHED.replace("self.power = True", "setattr(self, field, value)"),
    CACHED.replace("self.power = True", "self._part = other"),
    QUALIFIED.replace("import functools", "import functools\nfunctools.cached_property = other"),
    DIRECT.replace("class Cabinet:", "class Cabinet:\n    _part = other"),
    DIRECT.replace("self.power = True", "self._part = other"),
    DIRECT.replace("self.power = True", "self._part.tune = other"),
    DIRECT.replace("self._part = Speaker()", "if unknown: self._part = Speaker()"),
    DIRECT.replace("tune(self, channel)", "tune(self)"),
    DIRECT.replace("Cabinet().listen()", ""),
])
def test_unsafe_chains_decline(tmp_path, source):
    assert not observed(run(tmp_path, source, False, ask(source)))


def test_direction_requires_target_and_active_tier(tmp_path):
    wrong = ask(CACHED, "example.Other.tune")
    assert not observed(run(tmp_path, CACHED, False, wrong))
    with pytest.raises(ValueError):
        replace(wrong, stage_one=False)
    with pytest.raises(ValueError):
        replace(wrong, independent_stages=1)


def test_no_ambiguous_import_owner(tmp_path):
    (tmp_path / "functools.py").write_text("def cached_property(f): return 1\n")
    assert not observed(run(tmp_path, CACHED, False, ask(CACHED)))
