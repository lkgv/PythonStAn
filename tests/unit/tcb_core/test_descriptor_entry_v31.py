"""Closed-entry property semantics. Tests use syntax only and never import fixtures."""

from __future__ import annotations

from textwrap import dedent

import pytest

from pythonstan.clients_and_eval.descriptor_events_v31 import descriptor_events
from pythonstan.tcb_core.gates import finite_properties_v31 as gate
from pythonstan.tcb_core.gates.finite_extended_v31 import scalar_digest

MODEL = """class Volume:
    def __init__(self, value):
        self.level = value

    @property
    def level(self):
        return self._level

    @level.setter
    def level(self, value):
        self._level = limit(value)
        return 101


def limit(x):
    return x if x <= 8 else 8


def unused():
    return 0
"""

ENTRY = """import device

def sample():
    return device.Volume(30).level
"""

META = """class Driver:
    def send(self):
        return 15

class Registry(type):
    @property
    def handler(cls):
        return Driver()

class Job(metaclass=Registry):
    pass

def sample():
    return Job.handler.send()
"""


def proof(root, source=ENTRY, model=MODEL, **kwargs):
    (root / "main.py").write_text(dedent(source))
    (root / "device.py").write_text(dedent(model))
    return gate.prove_descriptors(root, "main", "sample", **kwargs)


def test_getter_and_setter_have_one_symbol_but_two_definitions(tmp_path):
    result, why = proof(tmp_path)
    assert result is not None and why is None
    write, read = result.accesses
    assert [write.kind, read.kind] == ["set", "get"]
    assert write.target == read.target == "device.Volume.level"
    assert write.definition_line == 10 and read.definition_line == 6
    assert (write.caller_line, read.caller_line) == (3, 4)
    assert result.invocation.result_digest == scalar_digest(8)
    assert set(result.invocation.calls) == {
        ("main.sample", "device.Volume.__init__", 4),
        ("main.sample", "device.Volume.level", 4),
        ("device.Volume.__init__", "device.Volume.level", 3),
        ("device.Volume.level", "device.limit", 11),
    }
    assert proof(tmp_path)[0] == result


def test_entry_only_projection_keeps_unrelated_and_external_edges(tmp_path):
    proof(tmp_path)
    left = {("main.unknown", "device.unused"), ("main.sample", "other.callback")}
    right = {("main.sample", "device.Volume"), ("main.sample", "device.unused")}
    before = frozenset(left | right)
    result = descriptor_events(tmp_path, "main", "sample", before)
    assert result.refusal is None and len(result.accesses) == 2
    assert left <= result.events.calls
    assert right.isdisjoint(result.events.calls)
    assert result.events.allocations == (("main.sample", "device.Volume", 4),)
    assert ("device.Volume.level", "device.limit") in result.events.calls
    assert before == left | right


def test_writes_update_the_same_record_through_an_alias(tmp_path):
    value, why = proof(
        tmp_path,
        """
        from device import Volume
        def sample():
            a = Volume(8)
            b = a
            a.level, b.level = 4, 5
            return b.level + a.level
    """,
    )
    assert why is None
    assert [x.kind for x in value.accesses] == ["set"] * 3 + ["get"] * 2
    assert value.invocation.result_digest == scalar_digest(10)


def test_receiver_evaluated_once_and_after_rhs(tmp_path):
    value, why = proof(
        tmp_path,
        """
        from device import Volume
        def host(obj):
            obj.level = obj.level + 1
            return obj
        def rhs(obj):
            obj.level = obj.level + 2
            return obj.level
        def sample():
            x = Volume(1)
            host(x).level = rhs(x)
            return x.level
    """,
    )
    assert why is None
    assert value.invocation.result_digest == scalar_digest(3)
    assert [x.caller for x in value.accesses] == [
        "device.Volume.__init__",
        "main.rhs",
        "main.rhs",
        "main.rhs",
        "main.host",
        "main.host",
        "main.sample",
        "main.sample",
    ]


def test_plain_field_and_dead_branch(tmp_path):
    value, why = proof(
        tmp_path,
        """
        from device import Volume
        def sample():
            x = Volume(3)
            x.raw = 9
            return x.level + x.raw if True else x.no_such_field
    """,
    )
    assert why is None and value.invocation.result_digest == scalar_digest(12)


def test_class_lookup_selects_a_metaclass_property(tmp_path):
    value, why = proof(tmp_path, META)
    assert why is None and value.invocation.result_digest == scalar_digest(15)
    (event,) = value.accesses
    assert (event.kind, event.target) == ("meta", "main.Registry.handler")
    assert set(value.invocation.allocations) == {("main.Registry.handler", "main.Driver", 8)}
    assert {x[1] for x in value.invocation.calls} == {"main.Registry.handler", "main.Driver.send"}


@pytest.mark.parametrize(
    "source",
    [
        "type = 1\n" + META,
        META.replace("class Registry(type):", "class Registry(object):"),
        META.replace("class Registry(type):", "class Registry(type):\n    def play(self): pass"),
        META.replace("handler", "mro"),
        META.replace("Job.handler", "Job().handler"),
        META.replace("Job.handler.send()", "Registry().handler.send()"),
        META.replace("metaclass=Registry", "metaclass=object"),
        META.replace("class Job(", "class Job(Driver, "),
        META.replace("class Job(", "@Registry\nclass Job("),
        META.replace("def handler(cls):", "def handler(cls, x):"),
        META.replace("return Driver()", "return Job.handler"),
        META.replace("return Driver()", "return cls.no_such_slot"),
    ],
)
def test_refuses_unsupported_metaclass_effects(tmp_path, source):
    assert proof(tmp_path, source)[0] is None


@pytest.mark.parametrize(
    "bad",
    [
        "property = 19\n" + MODEL,
        MODEL.replace("class Volume:", "class Volume:\n    def property(self): pass"),
        MODEL.replace("class Volume:", "class Volume:\n    def __getattr__(self, key): pass"),
        MODEL.replace("class Volume:", "class Volume:\n    def __setattr__(self, k, v): pass"),
        MODEL.replace("class Volume:", "class Volume:\n    __slots__ = ('x',)"),
        MODEL.replace("class Volume:", "class Volume(object):"),
        MODEL.replace("@property", "@custom"),
        MODEL.replace("@property", "@staticmethod\n    @property"),
        MODEL.replace("@level.setter", "@other.setter"),
        MODEL.replace("@level.setter", "@level.deleter"),
        MODEL.replace("def level(self, value):", "def differently(self, value):"),
        MODEL.replace("def level(self, value):", "def level(self):"),
        MODEL.replace("def level(self, value):", "def level(self, value, extra=0):"),
        MODEL.replace("def level(self):", "def level(self, default):"),
        MODEL.replace("return self._level", "return self.level"),
        MODEL.replace("self._level = limit(value)", "self.level = value"),
        MODEL.replace("self._level = limit(value)", "self.__level = value"),
        MODEL.replace("self._level = limit(value)", "setattr(self, '_level', value)"),
        MODEL.replace("return self._level", "return getattr(self, '_level')"),
        MODEL.replace("return self._level", "return self.__dict__['_level']"),
        MODEL.replace("return self._level", "return unknown"),
        MODEL.replace("return self._level", "return [x for x in []]"),
        MODEL.replace("return self._level", "return self"),
        MODEL.replace("return self._level", "raise RuntimeError()"),
        MODEL.replace("return self._level", "return self._level / 0"),
        MODEL + "\nimport asyncio\n",
        MODEL + "\nfrom custom import property\n",
        "this is ! invalid",
    ],
)
def test_any_unsupported_step_preserves_the_entire_prior_graph(tmp_path, bad):
    result, reason = proof(tmp_path, model=bad)
    assert result is None and reason
    prior = {("main.sample", "device.Volume"), ("main.sample", "device.unused")}
    view = descriptor_events(tmp_path, "main", "sample", prior)
    assert view.refusal and not view.accesses and not view.events.allocations
    assert view.events.calls == prior


@pytest.mark.parametrize(
    "source",
    [
        "def sample(): return 10",
        "from device import Volume\ndef sample(): return Volume.level",
        "import device\ndef sample(): device.Volume.level = 1",
        "from device import Volume\ndef sample(): return Volume(2).level()",
        "from device import Volume\ndef sample(): return Volume(value=3).level",
        "from device import Volume\ndef sample(x): return Volume(x).level",
        "import device\ndef sample(): return device.Volume(3).level + open('x')",
    ],
)
def test_partial_or_missing_access_proves_nothing(tmp_path, source):
    assert proof(tmp_path, source)[0] is None


def test_missing_setter_is_not_an_ordinary_field(tmp_path):
    module = MODEL[: MODEL.index("    @level.setter")]
    assert proof(tmp_path, model=module) == (None, "read-only property")


@pytest.mark.parametrize("fuel", [1, 0, -1, True, 17_000])
def test_fuel_and_depth(tmp_path, fuel):
    assert proof(tmp_path, fuel=fuel)[0] is None


def test_rechecks_identity_before_issuing_evidence(tmp_path, monkeypatch):
    read = gate.snapshot

    def replace_after_first_read(root):
        value = read(root)
        file = root / "device.py"
        if file.read_text() == MODEL:
            file.write_text(MODEL.replace("else 8", "else 5"))
        return value

    monkeypatch.setattr(gate, "snapshot", replace_after_first_read)
    assert proof(tmp_path) == (None, "changed sources")
