"""Never reuse a positive functools judgment across projects or builds."""

from __future__ import annotations

from collections import Counter

import pytest
from scripts.v31.constraint_receipts import collect

from pythonstan.tcb_core import ir_nodes as ir, orchestrator as core
from pythonstan.tcb_core.global_base import constraints_decorators as cd

MODULE = """\
from functools import wraps
import functools

def decorate(fn):
    @wraps(fn)
    def nested(a):
        return fn(a)
    return nested

@decorate
def show(a):
    return a

def example(fn):
    local = functools.wraps(fn)
    return local
"""


def capture(monkeypatch):
    checks = []
    original = cd._functools_untampered

    def spy(index):
        verdict = original(index)
        checks.append((index, verdict))
        return verdict

    monkeypatch.setattr(cd, "_functools_untampered", spy)
    return checks


def ensure_index(path):
    metrics = core._Telemetry(
        core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
    )
    session, *_ = core._frontend(str(path.resolve()), metrics)
    return session.sym_index


@pytest.mark.parametrize(
    "other,valid",
    [
        ("", True),
        ("import functools\nfunctools.wraps = lambda fn: fn\n", False),
        ("def edit(x, n, v): setattr(x,n,v)\n", False),
        ("def edit(x, n): delattr(x,n)\n", False),
        ("def edit(x, v): x.partial=v\n", False),
        ("def edit(x, v): x.harmless=v\n", True),
    ],
)
def test_full_build_checks_every_module_once_even_with_nested_wrappers(
    tmp_path, monkeypatch, other, valid
):
    (tmp_path / "app.py").write_text(MODULE)
    (tmp_path / "other.py").write_text(other)
    checks = capture(monkeypatch)
    rec = collect(tmp_path)
    assert rec["scopes"] >= 6
    assert [v for _, v in checks] == [valid]


def test_new_build_rechecks_changed_inputs_at_the_same_path(tmp_path, monkeypatch):
    (tmp_path / "app.py").write_text(MODULE)
    checks = capture(monkeypatch)
    first = collect(tmp_path)
    shadow = tmp_path / "functools.py"
    shadow.write_text("def wraps(f): return f\n")
    second = collect(tmp_path)
    shadow.unlink()
    third = collect(tmp_path)
    assert [v for _, v in checks] == [True, False, True]
    assert first == third and first != second


def test_wrong_index_cannot_authorize_wraps(tmp_path):
    src = tmp_path / "app.py"
    src.write_text(MODULE)
    good = ensure_index(tmp_path)
    scanned = cd.FunctoolsSnapshot(good)
    assert scanned.allows(good)
    src.write_text(MODULE + "\nfunctools.wraps = decorate\n")
    tampered = ensure_index(tmp_path)
    assert not scanned.allows(tampered)
    assert not cd.FunctoolsSnapshot(tampered).allows(tampered)
    assert scanned.allows(good)


def test_standalone_scope_still_checks_for_tampering(tmp_path, monkeypatch):
    (tmp_path / "app.py").write_text(MODULE)
    symbols = ensure_index(tmp_path)
    scopes = [symbols.get_scope_unit(i) for i in symbols.scope_ids_in_project()]
    module = next(s for s in scopes if s.kind == ir.ScopeKind.MODULE)
    scope = next(s for s in scopes if s.qualname == "app.example")
    writers = Counter(w for s in scope.stmts for w in ir.stmt_write_vars(s))
    checks = capture(monkeypatch)
    direct = cd._scan_functools_sites(scope, module, symbols, writers)
    fresh = cd.FunctoolsSnapshot(symbols)
    reused = cd._scan_functools_sites(scope, module, symbols, writers, fresh)
    assert direct == reused and direct.factory_sites
    assert [v for _, v in checks] == [True, True]
