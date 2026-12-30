"""Tests for global tamper evidence and local module seals."""

from __future__ import annotations

import pytest
from tests.fixtures.contract_mocks import StubTamperIndexView

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.smt_seal.module_sealer import (
    ModuleSealCertificate,
    SealStatus,
    StratifiedModuleSealer,
    evaluate_stratum2_seal,
)

pytestmark = pytest.mark.tier0


def test_slice_outside_write_prevents_a_seal() -> None:
    here, outside = StmtId(4), StmtId(100)
    view = StubTamperIndexView(dynamic_write_sites={"pkg.a": (outside, here)}, epoch=17)
    sealer = StratifiedModuleSealer()
    local = frozenset({here})
    assert sealer.evaluate_module("pkg.a", view, local, frozenset({here, outside})) == (
        ModuleSealCertificate("pkg.a", SealStatus.UNSEALED, 17, (here,))
    )
    included = frozenset({here, outside})
    assert sealer.evaluate_module("pkg.a", view, included, local).status is SealStatus.UNSEALED
    assert sealer.evaluate_module("pkg.a", view, included, included) == (
        ModuleSealCertificate("pkg.a", SealStatus.SEALED, 17, (here, outside))
    )


def test_escape_and_sys_modules_facts_override_local_disproof() -> None:
    view = StubTamperIndexView(escaped_globals={"pkg.a"}, sys_modules_writes={"pkg.b"})
    sealer = StratifiedModuleSealer()
    for name in ("pkg.a", "pkg.b"):
        assert sealer.evaluate_module(name, view, frozenset(), frozenset()).status is (
            SealStatus.UNSEALED
        )


def test_module_getattr_is_guarded_and_clean_module_seals() -> None:
    view = StubTamperIndexView(pep562_hooks={"dynamic"})
    sealer = StratifiedModuleSealer()
    assert sealer.evaluate_module("dynamic", view, frozenset(), frozenset()).status is (
        SealStatus.PEP562_GUARDED
    )
    assert (
        sealer.evaluate_module("static", view, frozenset(), frozenset()).status is SealStatus.SEALED
    )
    assert evaluate_stratum2_seal(True, True) is SealStatus.UNSEALED
