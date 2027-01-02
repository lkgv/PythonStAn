"""Guard linkage, packet replay, physical alias notes and independent proof checks."""

import pytest
from tests.soundness.indirection.installed.examples import BODY, HIDDEN, IDENTITY, REG
from tests.soundness.indirection.installed.installation_checks import verify
from tests.soundness.indirection.installed.installation_groups import (
    duplicate_counts,
    group,
    metadata,
)
from tests.soundness.indirection.installed.test_installed import BASE, SET_NAME, collect, one, roles
from tests.soundness.indirection.installed.test_replay import CACHED

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import Failure
from pythonstan.tcb_core.gates.indirection_v31.installation_plan import audit


@pytest.mark.parametrize(
    "code",
    [
        BODY,
        IDENTITY,
        HIDDEN,
        REG,
        SET_NAME,
        CACHED,
        CACHED.replace("functools", "plugin"),
        BASE + "def root():return Model().value",
    ],
)
def test_receipt_check(code):
    s = collect(code)
    rows = s.scan()
    notes = tuple(s.pending)
    assert rows or notes
    counts = verify(s.w, rows, notes)
    assert sum(counts.values()) == sum(len(row.path) for row in rows)
    assert not set(notes).intersection(audit(s.w, (*rows, *notes)).addresses.values())


@pytest.mark.parametrize(
    "operation",
    [
        "installation",
        "receiver-c3",
        "registration-shape",
        "framework-forward",
        "register",
        "external-import",
    ],
)
def test_tampered_steps(operation):
    s = collect(HIDDEN)
    row = one(s)
    invalid = tuple(
        x._replace(site=row.statement) if x.operation == operation else x for x in row.path
    )
    with pytest.raises(Failure):
        verify(s.w, (row._replace(path=invalid),), ())


def test_duplicate_identites():
    s = collect(BASE + "def root():return Model.value,Model.value")
    notes = metadata(s, s.scan())
    positions = group(s.scan(), notes)
    assert duplicate_counts(positions) == dict(
        positions=2,
        identities=1,
        repeated_identities=1,
        excess_positions=1,
        max_positions=2,
        multiple_receipts=0,
    )


def test_alias_classification():
    others = {
        "pkg/__init__.py": "from .impl import Field as Export\n",
        "pkg/impl.py": BASE.partition("class Model:")[0],
    }
    code = "from pkg import Export as Alias\nclass Owner:\n    mark=Alias()\ndef use():return Owner.mark"
    s = collect(code, others)
    row = one(s)
    links = metadata(s, (row,))[0]
    assert {"signed-alias", "signed-import", "signed-reexport", "signed-descriptor"} <= set(
        x[0] for x in links
    )
    assert all(any(step[1:] == entry[1:] for step in row.path) for entry in links)


def test_ordinary_import():
    s = collect(
        "from source import Field\nclass Item:\n    mark=Field()\ndef use():return Item.mark",
        {"source.py": BASE.partition("class Model:")[0]},
    )
    labels = {k for k, _, _ in metadata(s, (one(s),))[0]}
    assert labels == {"signed-import", "signed-descriptor"}


def test_local_assignment_tags():
    s = collect(BODY)
    notes = metadata(s, s.scan())
    points = group(s.scan(), notes)
    assert any("post-install" in p["tags"] for p in points)
    assert sum("namespace-alias" in x["tags"] for x in points) == 2


def test_standard_lazy_tag():
    s = collect(CACHED)
    assert {"standard-lazy"} == {k for k, _, _ in metadata(s, (one(s),))[0]}


def test_external_lazy_never_reaches_plan():
    s = collect(CACHED.replace("functools", "elsewhere"))
    assert not s.scan()
    assert len(s.pending) == 1
    assert not audit(s.w, s.pending).addresses


@pytest.mark.parametrize(
    "source",
    [
        "def read(x):return x.value\ndef use():return read(Model())",
        "def read(x):return x.value\ndef use():return read(x=Model())",
        "def read(x):return x.value\ndef use():return read(Model)",
        "def read(x):\n    alias=x\n    return alias.value\ndef use():return read(Model())",
        "class Consumer:\n    def read(self,x):return x.value\ndef use():return Consumer().read(Model())",
        "class Consumer:\n    @classmethod\n    def read(cls,x):return x.value\ndef use():return Consumer.read(Model())",
        "class Consumer:\n    @staticmethod\n    def read(x):return x.value\ndef use():return Consumer.read(Model())",
        "def read(x):return x.value\ndef use1():return read(Model())\ndef use2():return read(Model())",
    ],
)
def test_physical_caller(source):
    s = collect(BASE + source)
    row = one(s)
    assert roles(row, "formal-activation") == [row.caller + ".x"] and row.caller in roles(
        row, "bind"
    )
    assert "host-call" in row.gaps
    verify(s.w, s.scan(), ())


@pytest.mark.parametrize(
    "source",
    [
        "def read(x):return x.value\ndef use():return read(unknown)",
        "def read(x):return x.value\ndef use():return read(Other())",
        "def read(x):return x.value\ndef use():return unrelated(Model())",
        "def read(x):return x.value\ndef use():return read(Model(),3)",
        "def read(x):return x.value\ndef use():return read(bad=Model())",
        "def read(x):return x.value\ndef use():return read(Model(),x=Model())",
        "def read(x):return x.value\ndef use():return read(*[Model()])",
        "def read(x):return x.value\ndef use1():return read(Model())\ndef use2():return read(Other())",
        "def read(x):return x.value\ndef use1():return read(Model())\ndef use2():return read(Model)",
        "def read(x):\n    x=None\n    return x.value\ndef use():return read(Model())",
        "def read(x):\n    if x is None:return x.value\ndef use():return read(Model())",
        "def read(x):return x.value\ndef use(read):return read(Model())",
    ],
)
def test_no_actual_hypothesis(source):
    assert not collect(BASE + source).scan()


TYPED = "def read(x):\n    if isinstance(x,Model):return x.value\n"


def test_guarded_input():
    s = collect(BASE + TYPED)
    row = one(s)
    assert roles(row, "guard-class") == ["app.Model"] and roles(row, "positive-branch") == [
        "app.Model"
    ]
    assert "guarded-input" in row.gaps
    verify(s.w, s.scan(), ())


@pytest.mark.parametrize(
    "source",
    [
        TYPED.replace("isinstance(x,Model)", "not isinstance(x,Model)"),
        TYPED.replace("isinstance(x,Model)", "isinstance(x,Other)"),
        TYPED.replace("isinstance(x,Model)", "isinstance(y,Model)"),
        TYPED.replace("isinstance(x,Model)", "isinstance(x,Unknown)"),
        TYPED.replace("isinstance(x,Model)", "isinstance(x,(Other,Model))"),
        TYPED.replace("read(x)", "read(x,Model)"),
        TYPED.replace("read(x)", "read(x,isinstance)"),
        TYPED.replace("return x.value", "x=None;return x.value"),
        TYPED.replace("return x.value", "pass\n    else:return x.value"),
        "isinstance=lambda obj,cls:True\n" + TYPED,
        "def read(x):\n    if isinstance(x,Model):return\n    if isinstance(x,Model):return x.value",
    ],
)
def test_guard_refusals(source):
    assert not collect(BASE + source).scan()


META = """class Descriptor:
    def __get__(self,obj,cls=None):pass
class Maker(type):
    def __new__(meta,name,bases,ns):
        ns['extra']=0
        return super().__new__(meta,name,bases,ns)
class Item(metaclass=Maker):
    mark=Descriptor()
class Sub(Item):pass
def use():return Sub.mark
"""


def test_local_metaclass():
    s = collect(META)
    row = one(s)
    assert roles(row, "metaclass-forward") == ["app.Maker.__new__"]
    assert "app.Maker.__new__" not in roles(row, "bind")
    verify(s.w, s.scan(), ())


@pytest.mark.parametrize(
    "before,after",
    [
        ("ns['extra']", "ns['mark']"),
        ("ns['extra']", "ns[variable]"),
        ("return super().__new__(meta,name,bases,ns)", "return Other"),
        (
            "return super().__new__(meta,name,bases,ns)",
            "return super().__new__(meta,name,bases,{})",
        ),
        (
            "return super().__new__(meta,name,bases,ns)",
            'if name=="Sub":return Other\n        return super().__new__(meta,name,bases,ns)',
        ),
        ("ns['extra']=0", "ns.update(mark=0)"),
        ("ns['extra']=0", "side_effect(ns)"),
        ("ns['extra']=0", "alias=ns"),
        ("class Maker(type):", "class Maker(type):\n    def __getattribute__(self,key):return 0"),
        ("class Maker(type):", "class Maker(type):\n    def mro(self):return [object]"),
    ],
)
def test_local_metaclass_refusals(before, after):
    assert not collect(META.replace(before, after)).scan()


def test_private_name_not_inherited():
    s = collect(
        BASE.replace("value=Field()", "__value=Field()")
        + "class Sub(Model):\n    def use(self): return self.__value"
    )
    assert not s.scan()


def test_held_replacement_evidence():
    s = collect(BASE + "def edit():Model.value=None\ndef read():return Model.value")
    assert ("app.Model", "value") in s.blocked
    assert any(
        label == "value" and kind == "unordered-replacement" and sid in s.w.layout
        for _, label, sid, kind in s.mutations
    )
    assert not s.scan()


@pytest.mark.parametrize(
    "write",
    [
        "api.Field=None",
        "setattr(api,'Field',something)",
        "setattr(api,key,something)",
        "del api.Field",
        "delattr(api,'Field')",
    ],
)
def test_mutated_export(write):
    others = {"api.py": BASE.partition("class Model:")[0]}
    code = f"""import api
{write}
class Owner:
    item=api.Field()
def read():return Owner.item
"""
    s = collect(code, others)
    assert not s.scan() and s.module_edits


def test_unrelated_export_write():
    others = {"api.py": BASE.partition("class Model:")[0]}
    code = """import api
api.unrelated=None
class Owner:
    item=api.Field()
def read():return Owner.item
"""
    assert one(collect(code, others)).target == "api.Field.__get__"


def test_stale_lazy_export():
    code = (
        """import functools
functools.cached_property=unknown
"""
        + CACHED
    )
    assert not collect(code).scan()
