"""Matched path controls. Each expression is false for {} and true for {'stop': True}.

No benchmark names, model inputs or runtime observations inform these tests.
Only the early exit and the caller's input change within each matched pair.
"""

from __future__ import annotations

import pytest
from tests.soundness import test_initializer_driver as init
from tests.soundness import test_verified_alias as alias
from tests.soundness.test_alias_prefix import _address


RECIPES = (
    ("truth", "data"),
    ("lookup", "data.get('stop', False)"),
    ("membership", "'stop' in data"),
    ("literal_copy", "dict(data).get('stop')"),
    ("method_copy", "data.copy().get('stop')"),
    ("truth_builtin", "bool(data)"),
    ("length", "len(data)"),
    ("compare", "len(data) != 0"),
    ("list", "list(data)"),
    ("tuple", "tuple(data)"),
    ("type_test", "isinstance(data.get('stop'), bool)"),
    ("type_tuple", "isinstance(data.get('stop'), (bool, int))"),
    ("conjunction", "data and len(data)"),
    ("disjunction", "bool(data) or 'stop' in data"),
    ("ternary", "data['stop'] if 'stop' in data else False"),
    ("first_item", "data and list(data)[0] == 'stop'"),
    ("list_copy", "list(data).copy()"),
    ("sequence", "'stop' in tuple(data)"),
    ("guarded_default", "data.get('stop', bool(data))"),
    ("reverse", "not (len(data) == 0)"),
)


def exercise(path, family, expression, blocked):
    value = "{'stop':True}" if blocked else "{}"
    prefix = f"        if {expression}:\n            return\n"
    if family == "initializer":
        source = init.SOURCE.replace("        values=dict", prefix + "        values=dict")
        driver = init.DRIVER.replace("source = {}", "source = " + value)
        out = init.run(path, source=source, driver=driver)
        proofs = init.own(out)
        pair = init.PAIR
    else:
        assert family == "alias"
        source = alias.SRC.replace("        return backend.", prefix + "        return backend.")
        driver = alias.DRIVER.replace("values = {}", "values = " + value)
        out = alias.invoke(path, host=source, driver=driver, address=_address(source))
        proofs = alias.receipts(out)
        pair = alias.PAIR
    s = out.pt_solver
    assert not s._budget_exhausted
    assert all(c.current(s) and c.frame_current(s) for c in proofs)
    assert len(proofs) <= 1
    assert (pair in alias.exact(s.call_edges())) == bool(proofs)
    if proofs:
        event = proofs[0].event
        assert not s._call_evidence[event.host, event.site].callee_closed
    return bool(proofs)


@pytest.mark.parametrize("family", ["alias", "initializer"])
@pytest.mark.parametrize("name,expr", RECIPES)
def test_no_unnecessary_veto(tmp_path, family, name, expr):
    assert exercise(tmp_path / "permitted", family, expr, False)
    assert not exercise(tmp_path / "blocked", family, expr, True)


@pytest.mark.parametrize(
    "shadow",
    [
        "def len(value): return 0",
        "from unknown import len",
        "len = lambda value: 0",
    ],
)
def test_length_requires_signed_builtin(tmp_path, shadow):
    source = alias.SRC.replace(
        "        return backend.", "        if len(data): return\n        return backend."
    )
    host = shadow + "\n" + source
    assert not alias.receipts(alias.invoke(tmp_path, host=host, address=_address(host)))
