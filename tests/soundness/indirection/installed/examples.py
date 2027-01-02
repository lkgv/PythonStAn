"""Synthetic programs for installed attributes and dynamic registrations."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import ir_nodes as ir, orchestrator as core
from pythonstan.tcb_core.gates.witness_world_v31 import World


def world(source, others=None):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        for file, text in {"app.py": source, **(others or {})}.items():
            p = root / file
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text(text)
        metrics = core._Telemetry(
            core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
        )
        s, _, _, left = core._frontend(str(root.resolve()), metrics)
        units = {k: s.sym_index.get_scope_unit(k) for k in s.sym_index.scope_ids_in_project()}
        assert not left
        trees = [
            (u.module_qualname, s.module_trees[i], u.file_path.endswith("/__init__.py"))
            for i, u in units.items()
            if i in s.module_trees and u.kind is ir.ScopeKind.MODULE
        ]
        lens = Lens.from_trees(
            trees,
            {
                u.module_qualname: sha256(Path(u.file_path).read_bytes()).hexdigest()
                for u in units.values()
                if u.kind is ir.ScopeKind.MODULE
            },
        )
        return World(lens, units, s.residual_ports)


BODY = """class Marker:
    def __get__(self,obj,cls=None):return obj
    def __set__(self,obj,value):pass

class Shelf:
    mark=Marker()
    alias=mark
    def peek(self):return self.alias
    def put(self,value):self.mark=value

class Book(Shelf):pass
def cls_read():return Book.mark
def obj_read():return Book().mark
Shelf.copy=vars(Shelf)['mark']
def copied():return Shelf.copy
"""

IDENTITY = """from abc import ABCMeta
class Root(metaclass=ABCMeta):
    @classmethod
    def register(cls,other):
        type(cls).register(cls,other)
        return other

class Base(Root):pass
class Item:
    def __init__(self,key): self.key=key
    def __get__(self,obj,cls=None):return self.key

@Base.register
class Box(dict):
    marker=Item('m')
    values={}
    def item(self): return self.marker
    @classmethod
    def register_type(cls, name=None):
        def decorate(sub):
            cls.values[name or sub.__name__]=sub
            return sub
        return decorate

@Box.register_type(name='a')
class Sub(Box):
    def sub(self):return self.marker
"""

HIDDEN = """import framework
from framework.data import Descriptor,Model,Manager
from config import settings
if framework.VERSION >= (1,2):
    class Descriptor(Descriptor):
        def __get__(self,obj,owner=None):
            if obj is not None:raise AttributeError('class only')
            return owner.table[self.manager.key]

class Custom(Manager):
    def contribute_to_class(self,model,name):
        super().contribute_to_class(model,name)
        setattr(model,name,Descriptor(self))

class Extra(Custom):pass
def wrap(cls):
    if settings.OTHER:
        class Special(cls):pass
        return Special()
    else:
        return cls()

class Resource(Model):
    objects=wrap(Extra)

class Record(Resource):pass
def owner():return Record.objects
"""

REG = """class Field:
    def __init__(self,manager):
        self.manager=manager
    def __get__(self,obj,owner=None):
        return self.manager
class Provider:
    def contribute_to_class(self,owner,key):
        setattr(owner,key,Field(self))
    def find(self,key):return key

class Record:
    @classmethod
    def add_to_class(cls,key,value):
        value.contribute_to_class(cls,key)

manager=Provider()
manager.contribute_to_class(Record,'objects')
def lookup():return Record.objects.find(3)
"""
