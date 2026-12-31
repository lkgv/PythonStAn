"""Small immutable input snapshots for a guarded, single-entry proof.

Only an exact source-level sibling read can request input. Paths in the data do
not grant file access. Import resolution is restricted to the indexed project.
"""

from __future__ import annotations

import ast
import json
import os
import re
import stat
import tomllib
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import cast

from pythonstan.tcb_core.gates.finite_domain_v31 import (
    Bindings,
    Builtin,
    Frame,
    Unknown,
    require,
    scalar,
    text,
)


def _file(path: Path) -> bytes:
    require(not path.is_symlink() and path.is_file(), "not a regular input")
    if not hasattr(os, "O_NOFOLLOW"):
        raise Unknown("no no-follow support")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        meta = os.fstat(f.fileno())
        require(stat.S_ISREG(meta.st_mode) and meta.st_nlink == 1, "aliased input")
        require(meta.st_size <= 16384, "input size")
        raw = f.read(16385)
        require(len(raw) == meta.st_size, "changing input")
        return raw


class Inputs:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        require(not self.root.is_symlink() and self.root.is_dir(), "unsafe input directory")
        self.used: dict[str, bytes] = {}

    def read(self, name: str) -> str:
        require(re.fullmatch(r"[A-Za-z0-9][\w.-]{0,70}\.(json|toml)", name), "input name")
        require(name not in {"ground_truth.json", "manifest.json"}, "evaluation metadata")
        if name not in self.used:
            require(len(self.used) < 4, "input file budget")
            self.used[name] = _file(self.root / name)
        return text(self.used[name].decode("utf-8").replace("\r\n", "\n").replace("\r", "\n"))

    def seal(self, source_digest: str) -> str:
        if not self.used:
            return source_digest
        digest = sha256(b"source-and-data-v1\0" + bytes.fromhex(source_digest))
        for name, raw in sorted(self.used.items()):
            require(raw == _file(self.root / name), "changed input")
            digest.update(name.encode() + b"\0" + sha256(raw).digest())
        return digest.hexdigest()


def _method(n: ast.expr, label: str, arity: int) -> ast.expr:
    if not (isinstance(n, ast.Call) and len(n.args) == arity):
        raise Unknown("unrecognized read")
    if not (isinstance(n.func, ast.Attribute) and n.func.attr == label):
        raise Unknown("read method")
    return n.func.value


def sibling(call: ast.Call, frame: Frame, evaluate: Callable[[ast.expr, Frame], object]) -> str:
    with_name = _method(call, "read_text", 0)
    require(len(call.keywords) == 1 and call.keywords[0].arg == "encoding", "encoding")
    encoding = call.keywords[0].value
    require(isinstance(encoding, ast.Constant) and encoding.value == "utf-8", "encoding")
    path = _method(with_name, "with_name", 1)
    with_name = cast(ast.Call, with_name)
    if with_name.keywords or not isinstance(with_name.args[0], ast.Constant):
        raise Unknown("literal path")
    if not (isinstance(path, ast.Call) and not path.keywords and len(path.args) == 1):
        raise Unknown("Path call")
    filename = path.args[0]
    if not (isinstance(filename, ast.Name) and filename.id == "__file__"):
        raise Unknown("relative input origin")
    require(
        filename.id not in frame.fn.locals and filename.id not in frame.fn.module.bindings,
        "file shadow",
    )
    ctor = evaluate(path.func, frame)
    require(isinstance(ctor, Builtin) and ctor.name == "pathlib.Path", "Path shadow")
    return text(with_name.args[0].value)


def _checked(record: object) -> object:
    todo = [(record, 0)]
    count = 0
    while todo:
        value, depth = todo.pop()
        count += 1
        require(count <= 256 and depth <= 12, "data depth or nodes")
        if type(value) is dict:
            require(len(value) <= 128 and all(text(k) == k for k in value), "data keys")
            todo.extend((v, depth + 1) for v in value.values())
        elif type(value) is list:
            require(len(value) <= 128, "data array")
            todo.extend((v, depth + 1) for v in value)
        else:
            scalar(value)
    return record


def _unique(pairs: list[tuple[str, object]]) -> Bindings:
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate key")
    return obj


def decode(name: str, arg: object) -> object:
    body = text(arg)
    if name == "json.loads":
        return _checked(json.loads(body, object_pairs_hook=_unique))
    require(name == "tomllib.loads", "unmodeled data parser")
    return _checked(tomllib.loads(body))
