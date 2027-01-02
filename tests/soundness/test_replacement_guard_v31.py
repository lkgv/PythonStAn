"""A protected path may not ignore a cross-module replacement."""

import ast
from hashlib import sha256
from types import SimpleNamespace

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.gates.replacement_guard_v31 import check

BACKEND = """class Worker:
    def process(self, data, *, option=False):
        return data
worker = Worker()
process = worker.process
"""
PREFIX = """from pkg import backend as api
import builtins as b
import sys as s
from unittest.mock import patch as swap
def substitute(*args, **kwargs): return 1
"""
MODULES = ("pkg.backend", "pkg.front", "test_use")
LABELS = (
    "Worker",
    "process",
    "worker",
    "backend",
    "test_handler",
    "Reader",
    "__init__",
)


def context(statement):
    sources = {
        "pkg": "",
        "pkg.backend": BACKEND,
        "pkg.other": BACKEND,
        "pkg.front": "from . import backend\nclass Reader: pass\n",
        "test_use": "from pkg.front import Reader\ndef test_handler(): pass\n",
        "separate": PREFIX + statement + "\n",
    }
    rows = [(name, ast.parse(src), name == "pkg") for name, src in sources.items()]
    hashes = {name: sha256(src.encode()).hexdigest() for name, src in sources.items()}
    return SimpleNamespace(lens=Lens.from_trees(rows, hashes))


def verify(ctx, modules=MODULES, labels=LABELS):
    check(ctx, modules=iter(modules), labels=iter(labels))


@pytest.mark.parametrize(
    "statement",
    [
        "swap.object(api, 'process', substitute).start()",
        "swap('pkg.backend.process', substitute).start()",
        "import unittest.mock as m\nm.patch('pkg.backend.Worker.process', substitute).start()",
        "from unittest import mock as m\nwith m.patch.object(api.Worker,'process'): pass",
        "from unittest.mock import patch\n@patch('pkg.front.Reader')\ndef drive():pass",
        "swap('test_use.test_handler').start()",
        "handler=swap.object\nhandler(api,'process',substitute).start()",
        "p=swap('pkg.backend.worker')\nq=p\nq.start()",
        "p=swap.object(api, 'process', substitute)\nimport json as api\np.start()",
        "swap.multiple(api, process=substitute).start()",
        "swap.dict('sys.modules',{'pkg.backend': substitute}).start()",
        "swap.dict(s.modules,{},clear=True).start()",
        "m=api\nk='process'\np=swap.object(m,k)\nk='other'\nwith p:pass",
        "getattr(b,'setattr')(api,'process',substitute)",
        "name='set'+'attr'\nchange=getattr(b,name)\nchange(api,'process',substitute)",
        "def mutate(name):\n    getattr(b,name)(api,'process',substitute)",
        "from builtins import setattr as install\ninstall(api,'process',substitute)",
        "getattr(api,'__setattr__')('process',substitute)",
        "getattr(api,'__'+'dict__')['process']=substitute",
        "object.__setattr__(api,'process',substitute)",
        "api.Worker.process.__globals__['process']=substitute",
        "h=api.Worker.process\nns=h.__globals__\nns.update(process=substitute)",
        "api.Worker.process.__kwdefaults__.clear()",
        "api.worker.process.__func__.__kwdefaults__.pop('option')",
        "d=api.__dict__\nd['process']=substitute",
        "del api.process",
        "vars(api)['process']=substitute",
        "s.modules['pkg.backend']=substitute",
        "s.modules['pkg']=substitute",
        "from sys import modules as mods\nmods.update({'pkg.backend': substitute})",
        "mods=s.modules\nmods.setdefault('pkg.backend',substitute)",
        "del s.modules['pkg.front']",
        "s.modules |= {'pkg.backend':substitute}",
        "s.modules['pkg.backend'].process=substitute",
        "import operator\noperator.setitem(s.modules,'pkg.backend',substitute)",
        "s.modules.clear()",
        "getattr(s,'modules').pop('pkg.backend')",
        "from pkg import front\nfront.backend=substitute",
        "api.worker=substitute",
        "api.Worker.process=substitute",
        "api.Worker.__init__=substitute",
    ],
)
def test_source_replacements(statement):
    with pytest.raises(Refused):
        verify(context(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "swap.object(api, 'unrelated').start()",
        "swap('pkg.other.process').start()",
        "swap('external.transport.process',substitute).start()",
        "import external as other\nswap.object(other,'process',substitute).start()",
        "import external as other\nwith swap.object(other,'process'): pass",
        "with swap('external.transport.process'): pass",
        "import unittest.mock as mock\nwith mock.patch('external.api.process'): pass",
        "p=swap('pkg.backend.process', substitute)",
        "swap.object(api, 'process', substitute)",
        "if False: swap('pkg.backend.process').start()",
        "getattr(b,'print')(api,'process',substitute)",
        "getattr(b,'setattr')(api,'unrelated',substitute)",
        "getattr(api,'process')(1)",
        "x=api.Worker.process.__globals__['process']",
        "api.Worker.process.__globals__['other']=substitute",
        "from pkg import other\nother.Worker.process.__globals__['process']=substitute",
        "s.modules.update({'other':substitute})",
        "s.modules['pkg.other']=substitute",
        "m=s.modules.get('pkg.backend')",
        "api.noise=substitute",
        "def helper(): return api.process('data')",
        "class Unrelated:\n    def patch(self, *args): return self\n"
        "Unrelated().patch('pkg.backend.process').start()",
    ],
)
def test_benign_sources(statement):
    verify(context(statement))


def test_verdict_scoped_to_each_path_and_index():
    ctx = context("swap('pkg.backend.process').start()")
    verify(ctx, ("pkg.other",))
    verify(ctx, labels=("other",))
    with pytest.raises(Refused):
        verify(ctx)
    ctx.lens = context("swap('external.network.process').start()").lens
    verify(ctx)


def test_missing_or_empty_scope():
    ctx = context("")
    for modules, labels in [((), LABELS), (MODULES, ()), (("unknown",), LABELS)]:
        with pytest.raises(Refused):
            verify(ctx, modules, labels)


@pytest.mark.parametrize(
    "statement",
    [
        "p=swap.object(api,'process',substitute)\nif cond:p=swap.object(elsewhere,'a')\np.start()",
        "p=swap('pkg.other.other')\nif cond:p=swap('pkg.backend.process')\np.start()",
        "p=swap('pkg.backend.process') if cond else swap('external.other.process')\np.start()",
        "k='process'\nif cond:k='other'\nswap.object(api,k,substitute).start()",
        "k='other'\nif cond:k='process'\nswap.object(api,k,substitute).start()",
        "k='process' if cond else 'other'\nswap.object(api, k).start()",
        "import json\nx=api\nif cond: x=json\nswap.object(x,'process').start()",
        "import json\nx=api if cond else json\nswap.object(x,'process').start()",
        "fn=swap.object\nif cond:fn=print\nfn(api,'process').start()",
        "name='pkg.backend'\nif cond:name='pkg.other'\ns.modules[name]=substitute",
        "name='setattr'\nif cond:name='print'\ngetattr(b,name)(api,'process',substitute)",
        "d=api.Worker.process.__globals__\nif cond:d={}\nd['process']=substitute",
        "swap('src.pkg.backend.process').start()",
        "s.modules['src.pkg.backend']=substitute",
        "import src.pkg.backend as real\nswap.object(real,'process').start()",
        "import src.pkg.backend as real\nreal.Worker.process.__globals__['process']=substitute",
        "swap.dict('sys.modules',values={'pkg.backend': substitute}).start()",
        "class Suite:\n    def activate(self):\n        self.p=swap('pkg.backend.process')\n"
        "        self.p.start()",
        "m=s.modules.get('pkg.backend')\nswap.object(m,'process').start()",
    ],
)
def test_alternative_protected(statement):
    with pytest.raises(Refused):
        verify(context(statement))


@pytest.mark.parametrize(
    "statement",
    [
        "p=swap('external.other.process')\nif cond:p=swap('pkg.other.process')\np.start()",
        "k='right'\nif cond:k='left'\nswap.object(api,k,substitute).start()",
        "m='pkg.other' if cond else 'external.other'\ns.modules[m]=substitute",
        "name='dir' if cond else 'print'\ngetattr(b,name)(api,'process',substitute)",
        "swap('src.pkg.other.process').start()",
        "s.modules['src.pkg.other']=substitute",
        "import src.pkg.other as independent\nswap.object(independent,'process').start()",
        "def ordinary(x,name,arg):return getattr(x,name)(arg)",
        "unused=swap('pkg.backend.process')\nif True:unused=swap('pkg.other.process')\n"
        "unused.start()",
    ],
)
def test_alternatives_disjoint(statement):
    verify(context(statement))


def test_signed_source_root_and_canonical_names():
    tree = ast.parse("from unittest.mock import patch\npatch('pkg.backend.process').start()")
    ctx = SimpleNamespace(
        lens=Lens.from_trees(
            [("src.pkg.backend", ast.parse(BACKEND), False), ("separate", tree, False)],
            {"src.pkg.backend": "backend", "separate": "separate"},
        )
    )
    for mod in ("pkg.backend", "src.pkg.backend"):
        with pytest.raises(Refused):
            verify(ctx, [mod])
