"""Source evidence for open contracts on installed descriptor and ABC APIs.

An ordinary cache-miss path or identity registration suffices for a positive.
This audit never executes the dependency or approves a closure. The engine
also rejects lookalike project bindings and live writes to the imported name.
"""
from __future__ import annotations

import ast
from base64 import urlsafe_b64encode
import csv
from hashlib import sha256
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import PANEL, read

FILE = PUB / "scale3_s6c_descriptors.json"
SUMMARY = "pythonstan/tcb_core/gates/cached_descriptor_v31.py"


def load(root, path):
    key = path.split("/")[0].lower()
    files = [p for p in root.glob("*.dist-info/RECORD") if p.parent.name.split("-")[0].lower() == key]
    record, = files
    source = (root / path).read_bytes()
    _, signature, size = next(row for row in csv.reader(record.read_text().splitlines()) if row[0] == path)
    assert int(size) == len(source) and signature == (
        "sha256=" + urlsafe_b64encode(sha256(source).digest()).decode().rstrip("="))
    return ast.parse(source), dict(path=path, sha256=sha256(source).hexdigest(),
                                    distribution=record.parent.name.removesuffix(".dist-info"),
                                    record=sha256(record.read_bytes()).hexdigest())


def one(root, kind, label):
    node, = [n for n in root.body if isinstance(n, kind) and n.name == label]
    assert not node.decorator_list
    return node


def call(node, expected):
    item, = [n for n in ast.walk(node) if isinstance(n, ast.Call) and ast.unparse(n) == expected]
    return item.lineno


def forwarding(node):
    assert ast.unparse(node.bases[0]) == "_cached_property"
    fn = one(node, ast.FunctionDef, "__get__")
    match fn.body:
        case [ast.With(body=[ast.Return(value=ast.Call() as expr)])]:
            assert ast.unparse(expr) == "super().__get__(instance, owner)"
            return expr.lineno
    raise ValueError("Missing delegation")


def registration(path, tree):
    if path.endswith("/__init__.py"):
        line, = [n.lineno for n in tree.body if isinstance(n, ast.ImportFrom)
                 and ast.unparse(n) == "from .abstract import Thenable"]
        return {"reexport": line}
    cls = one(tree, ast.ClassDef, "Thenable")
    meta, = cls.keywords
    assert meta.arg == "metaclass" and ast.unparse(meta.value) == "abc.ABCMeta"
    fn, = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "register"]
    assert [ast.unparse(d) for d in fn.decorator_list] == ["classmethod"]
    assert ast.unparse(fn.args) == "cls, other"
    assert [ast.unparse(s) for s in fn.body] == ["type(cls).register(cls, other)", "return other"]
    return {"class": cls.lineno, "register": fn.lineno, "identity": fn.body[-1].lineno}


def implements(path, module):
    if path.startswith("vine/"):
        return registration(path, module)
    if path.endswith("/__init__.py"):
        line, = [n.lineno for n in module.body if isinstance(n, ast.ImportFrom)
                 and ast.unparse(n) == "from .objects import cached_property"]
        return {"reexport": line}
    cls = one(module, ast.ClassDef, "cached_property")
    init = one(cls, ast.FunctionDef, "__init__")
    if ast.unparse(cls.bases[0]) == "property":
        init_at = call(init, "super().__init__(fget, doc=doc)")
        fn = one(cls, ast.FunctionDef, "__get__")
        guard, = [n for n in fn.body if isinstance(n, ast.If) and ast.unparse(n.test) == "value is _missing"]
        get_at = call(guard, "self.fget(obj)")
    else:
        assert any(isinstance(n, ast.Try) and ast.unparse(n.body[0]) ==
                   "from functools import cached_property as _cached_property" for n in module.body)
        init_at = call(init, "super().__init__(fget)")
        get_at = forwarding(cls)
    return dict(declaration=cls.lineno, init=init_at, getter=get_at)


def build(base, engine):
    assert sys.version_info[:2] == (3, 12)
    info = []
    for file in ("werkzeug/utils.py", "kombu/utils/objects.py", "kombu/utils/__init__.py",
                 "vine/abstract.py", "vine/__init__.py"):
        for uid in PANEL:
            root = base / "deps" / str(uid)
            if (root / file).exists():
                tree, data = load(root, file)
                info.append(dict(uid=uid, **data, lines=implements(file, tree)))
    module = (engine / SUMMARY).read_bytes()
    families = Path(SUMMARY).with_name("property_families_v31.py")
    return dict(signed=sha256(module).hexdigest(), abc=sha256((engine / families).read_bytes()).hexdigest(),
                summaries=info, python="3.12", permits_closure=False)


def validate(data):
    assert data["permits_closure"] is False and data["python"] == "3.12"
    paths = {r["path"] for r in data["summaries"]}
    assert paths == {"werkzeug/utils.py", "kombu/utils/objects.py", "kombu/utils/__init__.py",
                     "vine/abstract.py", "vine/__init__.py"}
    assert {r["distribution"] for r in data["summaries"]} == {
        "Werkzeug-2.2.3", "werkzeug-3.1.9", "kombu-5.3.7", "vine-5.1.0"}
    assert len(data["signed"]) == len(data["abc"]) == 64
    for row in data["summaries"]:
        assert row["uid"] in PANEL and len(row["sha256"]) == len(row["record"]) == 64
        assert row["lines"] and min(row["lines"].values()) > 0
    return digest(data)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or args and (len(args) != 3 or args[0] != "--build"):
        raise ValueError("Use [--build STAGING ENGINE]")
    if args:
        data = build(Path(args[1]), Path(args[2]))
        validate(data)
        use(FILE, data)
    print(FILE.name, validate(read(FILE)))
