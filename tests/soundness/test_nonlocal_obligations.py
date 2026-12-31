"""Nonlocal requests must contain declarations and an independent usage or writer."""

import json

import pytest
from scripts.v31.fp_directory import Directory
from scripts.v31.fp_obligations import ScopeBook, Task, answer, job
from scripts.v31.fp_prepare import pack, rid, save, use

from pythonstan.tcb_core.options import ContractKind as K

SOURCE = """
class Left:
    def operate(self): return 1

class Right:
    def operate(self): return 2

def factory(cond):
    if cond: return Left()
    return Right()

def guard(obj):
    if isinstance(obj, Left): return obj
    raise ValueError()

def use(cond):
    return guard(factory(cond)).operate()

def local():
    return {'key': Left()}

class Store:
    def __init__(self):
        self.mapping = {}
        self.svc = Left()

    def register(self):
        self.mapping["left"] = Left()

    def find(self, k):
        return self.mapping[k]

    def invoke(self):
        return self.svc.operate()

    def by_name(self,name):
        return getattr(self, f'apply_{name}')()

    def apply_x(self):
        return 1

    def load(self,default=None,inc=False,many=False):
        if inc: return (7, 4)
        if many: return (9, 5)
        return default

    def item(self):
        d = (None, MISSING)
        _, data=self.load(default=d)
        if data is MISSING: raise KeyError()
        return data
"""


@pytest.fixture
def project(tmp_path):
    (tmp_path / "box.py").write_text(SOURCE)
    return Directory(tmp_path, [])


def test_families_and_guard_evidence(project):
    tasks = list(ScopeBook(project.prod).tasks())
    assert {t.kind for t in tasks} >= {
        K.MAP.value,
        K.FIELD.value,
        K.PREFIX.value,
        K.NORMAL.value,
        K.ENVELOPE.value,
        "sentinel",
    }
    for t in tasks:
        assert t.related and t.scope not in t.related and t.scope != "box.local"
        built = job(project, t)
        assert built["messages"][1]["content"].startswith(project.book.prefix)
        if t.kind == "sentinel":
            payload = json.loads(built["messages"][1]["content"][len(project.book.prefix) :])
            assert "return default" in payload["program"]
            assert "data is MISSING" in str(payload["related"])
        if t.kind == K.MAP.value:
            assert t.scope == "box.Store.find"
            assert "box.Store.register" in t.related


def test_request_hash_binds_both_method_and_caller(tmp_path, project):
    table, requests = pack(project)
    assert table["rows"] and all(rid(v) == k for k, v in requests.items())
    (tmp_path / "box.py").write_text(SOURCE.replace("is MISSING", "is OTHER"))
    other = Directory(tmp_path, [])
    t = next(t for t in ScopeBook(project.prod).tasks() if t.kind == "sentinel")
    assert rid(job(other, t)) != rid(job(project, t))


@pytest.mark.parametrize(
    ("members", "status"),
    [
        ([], "abstain"),
        (["box.Left", "box.Right"], "request"),
        (["x", "x"], "schema"),
        ([None], "schema"),
        ("box.Left", "schema"),
        (list("ABCDEF"), "cardinality"),
    ],
)
def test_check_shapes_before_verification(members, status):
    t = Task(K.ENVELOPE.value, "box.factory", "return", ("box.use",), "")
    ans = dict(status="ok", finish_reason="stop", content=json.dumps({"members": members}))
    proposed, why = answer(t, ans)
    assert why == status and (proposed is not None) == (status == "request")


def test_lock_does_not_overwrite(tmp_path):
    p = tmp_path / "inventory.json"
    use(p, ["record"])
    use(p, ["record"])
    with pytest.raises(ValueError):
        use(p, ["changed"])
    with pytest.raises(ValueError):
        save("../outside", [])
