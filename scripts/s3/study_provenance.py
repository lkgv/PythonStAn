"""Freeze an observation-side source audit against already checked-out revisions.

Only a confirmed test replacement of a production binding can affect the
secondary stratum. Trace data are aggregated. The code, mocked binding and
recorded observation can be linked at a coordinate, not at an individual event.
"""
from __future__ import annotations

import ast
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_tables import PANEL, read

BOOK = PUB / "scale3_type_provenance.json"


def point(link):
    path, line = link.rsplit(":", 1)
    assert path.endswith(".py") and not Path(path).is_absolute() and ".." not in Path(path).parts
    return path, int(line.split("-")[0])


def original(source, pos, target):
    name = target.split(".")[-1]
    original = [st for st in source.body if getattr(st, "name", None) == name]
    assert len(original) == 1 and original[0].lineno == pos
    assert isinstance(original[0], (ast.FunctionDef, ast.ClassDef))
    assert not original[0].decorator_list
    for n in ast.walk(source):
        assert not (isinstance(n, ast.Global) and name in n.names)
    for n in source.body:
        if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            continue
        for part in ast.walk(n):
            if isinstance(part, ast.Name) and not isinstance(part.ctx, ast.Load):
                assert part.id != name
            if isinstance(part, ast.alias):
                assert (part.asname or part.name.split(".")[0]) not in {name, "*"}


def interference(tree, names):
    """Bounded negative search, not a whole-language alias analysis."""
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load):
            if n.attr in names:
                yield n.lineno
        if isinstance(n, ast.Call) and len(n.args) >= 2:
            key = n.args[1]
            if isinstance(key, ast.Constant) and key.value in names:
                if ast.unparse(n.func).split(".")[-1] in {"setattr", "delattr", "__setattr__", "__delattr__"}:
                    yield n.lineno


def assertion(tree, patch):
    _, pos = point(patch["test"])
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and n.lineno == pos]
    hits = [n for n in nodes if ast.unparse(n.func) == patch["kind"]]
    assert len(hits) == 1 and not hits[0].keywords and len(hits[0].args) == 1
    assert ast.literal_eval(hits[0].args[0]) == patch["target"]
    if patch["kind"] == "patch":
        assert any(isinstance(n, ast.ImportFrom) and n.module == "unittest.mock"
                   and any(a.name == "patch" and not a.asname for a in n.names) for n in tree.body)
    elif patch["kind"] == "mocker.patch":
        assert any(isinstance(n, ast.FunctionDef) and n.lineno < pos <= n.end_lineno and
                   "mocker" in {a.arg for a in n.args.args} for n in tree.body)
    else:
        assert patch["kind"] == "self.patching" and len(patch["fixture"]) == 2


def imported(tree, target, name, lineno):
    return any(isinstance(n, ast.ImportFrom) and not n.level and n.module and n.lineno == lineno
               and any(f"{n.module}.{a.name}" == target and (a.asname or a.name) == name for a in n.names)
               for n in ast.walk(tree))


def consumer(tree, patch, key):
    start, end = patch["bind"], patch["invoke"]
    target = patch["target"]
    if not imported(tree, target, key, start):
        obj, field = target.rsplit(".", 1)
        assert imported(tree, obj, obj.split(".")[-1], start - 1)
        expr = obj.split(".")[-1] + "." + field
        assert any(isinstance(n, ast.Assign) and n.lineno == start and ast.unparse(n.value) == expr
                   and list(map(ast.unparse, n.targets)) == [key] for n in ast.walk(tree))
    assert any(isinstance(n, ast.Call) and n.lineno == end and ast.unparse(n.func) == key
               for n in ast.walk(tree))


def verify_patch(get, record):
    p = record["patch"]
    source, pos = point(p["definition"])
    module = source.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    assert module == p["target"].rsplit(".", 1)[0]
    original(get(source), pos, p["target"])
    assertion(get(point(p["test"])[0]), p)
    if p["fixture"]:
        (f, a), (g, b) = map(point, p["fixture"])
        assert f == g
        node = next(n for n in ast.walk(get(f)) if isinstance(n, ast.FunctionDef) and n.lineno < a < b <= n.end_lineno)
        code = ast.unparse(node)
        assert "new=MagicMock" in code and "monkeypatch.setattr(path, value)" in code
    consumer(get(p["consumer"]), p, record["name"].split(".")[-1])


def tag_capture(row, truth):
    if not row.get("patch"):
        return
    patch = row["patch"]
    observed = sorted([line, phase] for m, q, line, k, info, phase in truth["types"]
                      if ".".join((m, q, k)) == row["name"] and info[0] == patch["observed"])
    assert observed
    patch["observations"] = observed


def project(base, uid, cases):
    assert uid in PANEL
    ref, truth = read(base / f"{uid}.verified.json"), read(base / "truth" / f"{uid}.json")
    assert ref["uid"] == truth["summary"]["uid"] == uid
    assert ref["pin"] == truth["summary"]["pin"]
    types = digest(truth["types"])
    assert types == truth["summary"]["per_field"]["types"]
    files = {}
    def get(f):
        src = (base / "source" / str(uid) / f).read_bytes()
        files[f] = sha256(src).hexdigest()
        assert files[f] == ref["files"][f]
        return ast.parse(src)

    targets = defaultdict(set)
    for item in cases:
        for link in item["links"]:
            f, start = point(link)
            end = int(link.split(":")[-1].split("-")[-1])
            assert 1 <= start <= end <= get(f).body[-1].end_lineno
        if item.get("patch"):
            tag_capture(item, truth)
            verify_patch(get, item)
            name = item["patch"]["target"]
            targets[name.split(".")[0]].add(name.split(".")[-1])
    scanned = {}
    for pkg, names in targets.items():
        for f in sorted(ref["files"]):
            if f.startswith(pkg + "/") and f.endswith(".py"):
                tree = get(f)
                assert not list(interference(tree, names))
                scanned[f] = files[f]
    assert scanned and ref["url"].startswith("https://github.com/")
    return dict(pin=ref["pin"], tree=ref["tree"], url=ref["url"].removesuffix(".git"),
                types=types, paths=files, scan=dict(files=len(scanned), sha256=digest(scanned),
                names=sorted(k for keys in targets.values() for k in keys), writes=0))


def check(book):
    keys = set()
    for r in book["entries"]:
        uid = r["uid"]
        assert uid in PANEL and (uid, r["name"]) not in keys
        keys.add((uid, r["name"]))
        project = book["sources"][str(uid)]
        assert len(project["pin"]) == 40 and len(project["types"]) == 64
        for link in r["links"]:
            assert len(project["paths"][point(link)[0]]) == 64
        assert bool(r.get("patch")) == (r["category"] == "symbol patch")
        if r.get("patch"):
            p = r["patch"]
            assert p["observed"] == "unittest.mock.MagicMock" and p["observations"]
            assert project["scan"]["writes"] == 0 and project["scan"]["files"] > 0
            assert p["target"].split(".")[-1] in project["scan"]["names"]
    assert len(keys) == 31 and sum("patch" in r for r in book["entries"]) == 5
    return book


def generate(base, cases):
    index = defaultdict(list)
    for row in cases:
        index[row["uid"]].append(row)
    refs = {str(k): project(base, k, v) for k, v in index.items()}
    return check(dict(entries=cases, sources=refs))


if __name__ == "__main__":
    a = sys.argv[1:]
    if not __debug__ or (a and (len(a) != 3 or a[0] != "--build")):
        raise ValueError("Use [--build STAGING ANNOTATIONS]")
    if a:
        use(BOOK, generate(Path(a[1]), read(Path(a[2]))))
    book = check(read(BOOK))
    print(BOOK.name, len(book["entries"]), digest(book))
