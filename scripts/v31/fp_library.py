"""Separate project input with the same production paths and bytes, no fixtures."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.frontend.semantic_index_v31 import Lens, production
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.input_audit import files, require, require_tree
from scripts.v31.native import DEV


def keep(path):
    module = ".".join(Path(path).with_suffix("").parts)
    return production(module.removesuffix(".__init__").removeprefix("src."))


def library(uid, root):
    require_tree(uid, root)
    dst = WORK / "library" / str(uid)
    rows = {p: h for p, h in files(root).items() if keep(p)}
    if not dst.is_dir():
        dst.parent.mkdir(exist_ok=True, parents=True)
        with TemporaryDirectory(dir=dst.parent) as tmp:
            tmp = Path(tmp)
            for rel in rows:
                (tmp / rel).parent.mkdir(exist_ok=True, parents=True)
                (tmp / rel).write_bytes((root / rel).read_bytes())
            require(uid, rows, files(tmp))
            try:
                tmp.rename(dst)
            except OSError:
                if not dst.is_dir():
                    raise
    require(uid, rows, files(dst))
    return dst


if __name__ == "__main__":
    for project in DEV:
        path = MASK / str(project)
        only = library(project, path)
        lens = Lens(only, non_test=False)
        assert lens.digest == Lens(path).digest
        assert all(production(m) for m in lens.modules)
        print(project, len(files(path)), len(files(only)), lens.digest[:14], flush=True)
