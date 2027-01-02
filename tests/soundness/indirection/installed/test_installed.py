"""Fresh, unexecuted Python fragments. Positive, adversarial and mutation cases."""

from collections import Counter
from types import SimpleNamespace

import pytest
from tests.soundness.indirection.installed.examples import BODY, HIDDEN, IDENTITY, REG, world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.installation_routes import (
    ACCESS,
    CALL,
    Search,
    access_reason,
    channel,
)


def collect(code, others=None):
    s = Search(world(code, others))
    s.scan()
    return s


def names(s):
    return {(r.caller, r.target) for r in s.scan()}


def family(s):
    return Counter(r.family for r in s.scan())


def one(s):
    assert len(s.scan()) == 1, (s.scan(), s.stats, s.reasons)
    return s.scan()[0]


def roles(row, key):
    return [s.symbol for s in row.path if s.operation == key]


def mocked(w):
    return SimpleNamespace(
        world=w,
        ev=SimpleNamespace(closed=set(), known=set(), exact=set()),
        table=SimpleNamespace(stop=False, events={}),
    )


def test_alias_and_access():
    s = collect(BODY)
    assert names(s) == {
        ("app.Shelf.peek", "app.Marker.__get__"),
        ("app.Shelf.put", "app.Marker.__set__"),
        ("app.cls_read", "app.Marker.__get__"),
        ("app.obj_read", "app.Marker.__get__"),
        ("app.copied", "app.Marker.__get__"),
    }
    for row in s.scan():
        assert native.signed_target(row)
        assert channel(row) == ACCESS
        assert access_reason(s.w, row) is None
        assert native.reason(s.w, row) == "location"
        if row.caller == "app.cls_read":
            assert roles(row, "access-role") == ["class"] and roles(row, "access-receiver") == [
                "app.Book"
            ]
        if row.caller == "app.obj_read":
            assert roles(row, "access-role") == ["object"] and roles(row, "access-receiver") == [
                "app.Book"
            ]
        if row.caller == "app.copied":
            assert roles(row, "raw-entry") == ["mark"]


def test_register():
    s = collect(REG)
    assert names(s) == {("app.lookup", "app.Field.__get__"), ("app.lookup", "app.Provider.find")}
    access, call = sorted(s.scan(), key=lambda r: channel(r))
    assert channel(access) == ACCESS and channel(call) == CALL
    assert roles(call, "capture") == roles(call, "capture-load") == ["manager"]
    assert set(roles(call, "bind")) >= {
        "app.Provider.contribute_to_class",
        "app.Field.__init__",
        "app.Field.__get__",
        "app.Provider.find",
    }
    assert native.reason(s.w, call) is None and native.signed_target(call)


def test_add_to_class():
    code = REG.replace(
        "manager.contribute_to_class(Record,'objects')", "Record.add_to_class('objects',manager)"
    )
    s = collect(code)
    assert len(s.scan()) == 2, (s.stats, s.reasons)
    for r in s.scan():
        assert "app.Record.add_to_class" in roles(r, "bind")
        assert "app.Provider.contribute_to_class" in roles(r, "bind")


@pytest.mark.parametrize(
    "edit",
    [
        ("value.contribute_to_class(cls,key)", "value.contribute_to_class(key,cls)"),
        ("value.contribute_to_class(cls,key)", "value.contribute_to_class(cls,other)"),
        ("@classmethod", "@staticmethod"),
        ("def add_to_class(cls,key,value):", "def add_to_class(cls,key):"),
    ],
)
def test_bad_helper(edit):
    code = REG.replace(
        "manager.contribute_to_class(Record,'objects')", "Record.add_to_class('objects',manager)"
    )
    assert not collect(code.replace(*edit)).scan()


def test_conditional_class():
    row = one(collect(HIDDEN))
    assert row.target == "app.Descriptor.__get__"
    assert row.family == "Installed.access.framework.read"
    assert {
        "external-carrier-initializer",
        "external-bootstrap",
        "conditional-class",
        "framework-super",
        "factory-branch",
        "external-order",
    } <= set(row.gaps)
    assert "app.Custom.contribute_to_class" not in roles(row, "bind")
    assert roles(row, "registration-shape") == ["app.Custom.contribute_to_class"]
    assert roles(row, "registration-key") == ["objects"]
    assert roles(row, "class-replacement") == ["app.Descriptor"]
    assert "framework.data.Descriptor" in roles(row, "external-import")
    assert "app.Extra" in roles(row, "factory-return")


@pytest.mark.parametrize(
    "edit",
    [
        ("framework.VERSION >= (1,2)", "False"),
        ("framework.VERSION >= (1,2)", "True"),
        ("import framework", "import typing as framework"),
        ("framework.VERSION >= (1,2)", "framework.VERSION > framework.VERSION"),
        ("Descriptor(Descriptor):", "Descriptor(Descriptor,Manager):"),
        ("Descriptor(Descriptor):", "Descriptor(str):"),
        (
            "class Descriptor(Descriptor):",
            "class Descriptor(Descriptor):\n        def __init__(self):pass",
        ),
        ("def __get__(self,obj,owner=None):", "def __get__(self,obj):"),
        ("super().contribute_to_class(model,name)", "pass"),
        ("super().contribute_to_class(model,name)", "super().contribute_to_class(name,model)"),
        ("super().contribute_to_class(model,name)", "super().contribute_to_class(model,'objects')"),
        ("setattr(model,name,Descriptor(self))", "setattr(model,key,Descriptor(self))"),
        ("setattr(model,name,Descriptor(self))", "setattr(model,name,Descriptor(model))"),
        ("setattr(model,name,Descriptor(self))", "setattr(model,name,Descriptor(self,self))"),
        ("setattr(model,name,Descriptor(self))", "setattr(model,name,Descriptor())"),
        ("setattr(model,name,Descriptor(self))", "if name: setattr(model,name,Descriptor(self))"),
        ("setattr(model,name,Descriptor(self))", "setattr(other,name,Descriptor(self))"),
        (
            "setattr(model,name,Descriptor(self))",
            "setattr(model,name,Descriptor(self))\n        setattr(model,name,None)",
        ),
        ("class Resource(Model):", "class Resource:"),
        ("class Resource(Model):", "from unrelated.data import Other\nclass Resource(Other):"),
        ("objects=wrap(Extra)", "objects=wrap(Extra,3)"),
        ("objects=wrap(Extra)", "objects=wrap(unknown)"),
        ("return cls()", "return cls(2)"),
        ("return cls()", "return Special()"),
        ("return cls()", "return other()"),
        ("if settings.OTHER:", "if cls:"),
        ("class Record(Resource):pass", "class Record(Resource):objects=None"),
        ("class Record(Resource):pass", "class Record(Resource):pass\nRecord.objects=None"),
        ("def owner():return Record.objects", "def owner(Record):return Record.objects"),
        ("class Extra(Custom):pass", "class Extra(Custom):contribute_to_class=None"),
        ("class Custom(Manager):", "setattr=lambda *a:None\nclass Custom(Manager):"),
        ("class Custom(Manager):", "super=lambda:None\nclass Custom(Manager):"),
        ("class Extra(Custom):pass", "Descriptor=unknown\nclass Extra(Custom):pass"),
    ],
)
def test_framework_refusals(edit):
    assert not collect(HIDDEN.replace(*edit)).scan()


def test_class_preserving_decorators():
    s = collect(IDENTITY)
    assert names(s) == {
        ("app.Box.item", "app.Item.__get__"),
        ("app.Sub.sub", "app.Item.__get__"),
    }, (s.stats, s.reasons)
    sub = next(r for r in s.scan() if r.caller == "app.Sub.sub")
    assert "app.Root.register" in roles(sub, "bind")
    assert "app.Box.register_type" in roles(sub, "bind")
    assert set(roles(sub, "class-identity")) == {"app.Box", "app.Sub"}


@pytest.mark.parametrize(
    "replacement",
    [
        "return cls",
        "return object()",
        "return maybe(other)",
        "return other()",
        "return 0",
        "other=0;return other",
    ],
)
def test_class_replacing_decorator(replacement):
    assert not collect(IDENTITY.replace("return other", replacement)).scan()


BASE = """class Field:
    def __get__(self,obj,cls=None):return 1
    def __set__(self,obj,value):pass
class Other:
    def __get__(self,obj,cls=None):return 2
class Model:
    value=Field()
"""


@pytest.mark.parametrize(
    "statement",
    [
        "Model.value=0",
        'setattr(Model,"value",None)',
        'delattr(Model,"value")',
        "del Model.value",
        "if flag:Model.value=Other()",
        "setattr(Model,unknown,Other())",
        "Field.__get__=lambda *a:None",
        "def change():Model.value=0",
        "Model.value=Other()\nModel.value=0",
    ],
)
def test_no_stale_member(statement):
    assert not collect(BASE + statement + "\ndef host():return Model.value").scan()


@pytest.mark.parametrize(
    "statement",
    ["Model.value=Other()", 'setattr(Model,"value",Other())', "A=Model\nA.value=Other()"],
)
def test_replacement(statement):
    code = BASE + "before=Model.value\n" + statement + "\ndef host():return Model.value\n"
    s = collect(code)
    assert names(s) == {("app", "app.Field.__get__"), ("app.host", "app.Other.__get__")}, (
        s.stats,
        s.reasons,
    )


@pytest.mark.parametrize(
    "extra",
    [
        "def host(Model):return Model.value",
        "class OtherType:\n    def host(self):return self.value",
        "class Bad(Model):\n    @staticmethod\n    def host(self):return self.value",
        "class Bad(Model):\n    def host(self):\n        self=Other()\n        return self.value",
        "class Bad(Model):\n    def __getattribute__(self,name):pass\n    def host(self):return self.value",
        "class Bad(Model):\n    value=1\n    def host(self):return self.value",
        "class OtherType:\n    value=1\nclass Bad(OtherType,Model):pass\ndef host():return Bad.value",
        "class Bad(Model):\n    def __setattr__(self,name,value):pass\n    def host(self):self.value=1",
        "def host():return Unknown.value",
        "def host():return Model().unrelated",
        "def host():return Model(1).value",
        "def host():\n    local=Model();local=Other()\n    return local.value",
    ],
)
def test_preserve_receiver(extra):
    assert not collect(BASE + extra).scan()


def test_receiver_classmethod():
    s = collect(BASE + "class Sub(Model):\n    @classmethod\n    def host(cls):return cls.value")
    assert roles(one(s), "access-role") == ["class"]


@pytest.mark.parametrize("receiver", ["type(self)", "self.__class__", "self"])
def test_runtime_type(receiver):
    s = collect(BASE + f"class Sub(Model):\n    def host(self):return {receiver}.value")
    assert roles(one(s), "access-receiver") == ["app.Sub"]


def test_class_store_does_not_call_descriptor():
    assert not collect(BASE + "Model.value=2").scan()


def test_source_alias_reexport():
    others = {
        "pkg/__init__.py": "from .impl import Field as Export\n",
        "pkg/impl.py": BASE.partition("class Model:")[0],
    }
    code = "from pkg import Export as Reexport\nAlias=Reexport\nclass Owner:\n    mark=Alias()\ndef use():return Owner.mark"
    row = one(collect(code, others))
    assert row.target == "pkg.impl.Field.__get__"
    assert len(roles(row, "import")) == 2 and roles(row, "alias")


def test_namespace_qualified():
    s = collect(
        "import backend as lib\nclass A:\n    slot=lib.Field()\ndef read():return A.slot",
        {"backend.py": BASE.partition("class Model:")[0]},
    )
    assert one(s).target == "backend.Field.__get__"


def test_namespace_shadow():
    other = {"backend.py": BASE.partition("class Model:")[0]}
    s = collect(
        "import backend as lib\nlib=unknown\nclass A:\n    slot=lib.Field()\ndef read():return A.slot",
        other,
    )
    assert not s.scan()


SET_NAME = """class Data:
    def __get__(self,instance,owner=None):return 1
class Register:
    def __set_name__(self,owner,key):
        setattr(owner,key,Data())
class Item:
    x=Register()
def host():return Item.x
"""


def test_set_name():
    row = one(collect(SET_NAME))
    assert row.target == "app.Data.__get__"
    assert roles(row, "set-name-shape") == ["app.Register.__set_name__"]


def test_set_name_alternative():
    code = SET_NAME.replace("setattr(owner,key,Data())", "setattr(owner,'other',Data())").replace(
        "return Item.x", "return Item.other"
    )
    assert one(collect(code)).target == "app.Data.__get__"


def test_bad_set_name():
    assert not collect(SET_NAME.replace("owner,key):", "owner,key,other):")).scan()


def test_post_install_no_set_name():
    code = SET_NAME.replace("    x=Register()", "    pass\nItem.x=Register()")
    assert not collect(code).scan()
