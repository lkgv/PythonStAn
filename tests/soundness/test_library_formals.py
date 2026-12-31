"""The open-library client preserves all positive coordinates and their order."""
from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.clients_and_eval.library_types_v31 import (
    TypeInferenceClient, assess_library_types, exposed_formals, open_formals,
)
from tests.soundness.test_formal_closure import SOURCE
from tests.soundness.test_verified_writeback import run


def coord(r):
    return r.module, r.lexical_scope, r.var_location


def test_open_bound_receiver_and_record_stability(tmp_path):
    out = run(tmp_path, SOURCE)
    s = out.pt_solver
    before = s.settled_publication()
    original = TypeInferenceClient().extract_project_types(out, current=True)
    result = assess_library_types(out)
    assert before is s.settled_publication()
    after = TypeInferenceClient().extract_project_types(out, current=True)
    assert after == original
    assert result.external == {("example", "Item._read", v) for v in ("self", "arg")}
    assert ("example", "Item._read", "self") in result.withdrawn
    for a, b in zip(original, result.records, strict=True):
        assert b == (replace(a, has_open_boundary=True) if coord(a) in result.external else a)
    again = open_formals(result.records, result.external)
    assert not again.withdrawn and again.records == result.records


def test_names_outside_a_local_scope(tmp_path):
    out = run(tmp_path, """class _A:
    class B:
        def __call__(self, first, /, other=1, *args, kw=2, **kwargs):
            return 1

def module_func(a):
    def inner(b):
        return b
    return inner(a)
""")
    keys = exposed_formals(out.sym_index)
    args = {"self", "first", "other", "args", "kw", "kwargs"}
    expected = {("example", "_A.B.__call__", x) for x in args}
    assert keys == expected | {("example", "module_func", "a")}


def test_library_view_rejects_unsettled_or_changed_solver(tmp_path, monkeypatch):
    out = run(tmp_path, SOURCE)
    s = out.pt_solver
    real = s.settled_publication
    monkeypatch.setattr(s, "settled_publication", lambda: None)
    with pytest.raises(ValueError, match="settled"):
        assess_library_types(out)
    monkeypatch.setattr(s, "settled_publication", real)
    original = TypeInferenceClient.extract_project_types

    def invalidate(*args, **kwargs):
        returned = original(*args, **kwargs)
        monkeypatch.setattr(s, "settled_publication", lambda: None)
        return returned

    monkeypatch.setattr(TypeInferenceClient, "extract_project_types", invalidate)
    with pytest.raises(ValueError, match="changed"):
        assess_library_types(out)
