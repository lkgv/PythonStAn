"""Source-only synthetic guards. Never import the subject classes."""

import pytest
from tests.soundness.indirection.fixture import world

from pythonstan.tcb_core.gates import witness_routes_v31 as gate
from pythonstan.tcb_core.gates.indirection_v31 import registry_table
from pythonstan.tcb_core.gates.indirection_v31.explicit_key import Scanner

SOURCE = """
available = True
class Base:
    def compute(self, n): return n
if available:
    class Extra:
        def compute(self, n): return n
def build():
    table = {'base': Base()}
    if available:
        table.update({'extra': Extra()})
    return table
class Service:
    def __init__(self):
        self.table = build()
    def select(self, label):
        return self.table[label]
    def process(self, n, name='base', config=None):
        option = name if name is not None else 'base'
        if config:
            option = config['value']
        backend = self.select(option)
        return backend.compute(n)
service = Service()
process = service.process
def public(n, key='base', override=None):
    return process(n, key, override)
"""


@pytest.mark.parametrize(
    "source",
    [
        SOURCE,
        SOURCE.replace("process(n, key, override)", "process(n,name=key,config=override)"),
        SOURCE.replace(
            "available = True",
            "try:\n    import optional\n    available = True\n"
            "except ImportError:\n    available = False",
        ),
    ],
)
def test_actual_call_and_non_default_registration(source):
    w = world(source)
    rows = list(Scanner(w).scan())
    assert len(rows) == 1
    row = rows[0]
    assert row.caller == "app.Service.process"
    assert row.target == "app.Extra.compute"
    assert row.level == "conditional"
    assert not gate.reason(w, row) and gate.signed_target(row)
    assert {
        "caller-reachability",
        "provided-key",
        "override-omitted",
        "conditional-class",
        "mutable-mapping",
        "registration-order",
    }.issubset(row.gaps)
    assert "default-activation" not in row.gaps
    assert all(x.site in w.layout for x in row.path)
    assert {p.operation for p in row.path} >= {
        "caller-bind",
        "provided-formal",
        "input-key",
        "write",
        "store",
        "lookup",
        "member",
        "bind",
    }
    assert all(other.target != row.target for other in registry_table.scan(w))
    assert list(Scanner(w).scan({row.statement})) == rows
    assert not list(Scanner(w).scan(set()))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("available = True", "available = False"),
        ("available = True", "available = True\navailable = False"),
        ("if available:\n        table", "if not available:\n        table"),
        (
            "table.update({'extra': Extra()})",
            "table.update({'extra': Extra(), 'extra': Base()})",
        ),
        ("return table", "table.clear()\n    return table"),
        ("return table", "table['extra']=Base()\n    return table"),
        ("'extra': Extra()", "'extra': Extra(n)"),
        ("return self.table[label]", "if False:\n            return self.table[label]"),
        ("self.select(option)", "self.select('base')"),
        ("        backend =", "        option='base'\n        backend ="),
        ("        backend =", "        if name!='base': return 0\n        backend ="),
        ("return backend.compute(n)", "return backend.compute()"),
        (
            "return backend.compute(n)",
            "backend=Base()\n        return backend.compute(n)",
        ),
        (
            "return backend.compute(n)",
            "if False:\n            return backend.compute(n)",
        ),
        ("Service()", "Service(42)"),
        ("return process(n, key, override)", "return process(n, 'base', override)"),
        (
            "return process(n, key, override)",
            "key='base'\n    return process(n, key, override)",
        ),
        ("return process(n, key, override)", "return process(n, key, override, key)"),
        (
            "return process(n, key, override)",
            "return process(n, key, {'value':'base'})",
        ),
        ("return process(n, key, override)", "return process(n, key, key)"),
        ("return process(n, key, override)", "return None"),
        ("def public(", "def _internal("),
        ("override=None", "override={'value':'base'}"),
    ],
)
def test_closed_conflicts(before, after):
    assert before in SOURCE
    assert not list(Scanner(world(SOURCE.replace(before, after))).scan())
