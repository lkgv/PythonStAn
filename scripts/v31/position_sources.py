"""Rebuild the exact masked ASTs transiently during independent reproduction."""

from __future__ import annotations

import ast
import tempfile
from pathlib import Path

from scripts.v31.input_audit import files, pins, require, require_tree
from scripts.v31.site_alignment import resolve_spans

from pythonstan.clients_and_eval.masked_type_evaluator import _AnnotationStripper


def map_fresh(uid, folder):
    base = folder / str(uid)
    coords = pins()[uid]
    require(uid, coords, files(base))
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / str(uid)
        for rel in sorted(coords):
            output = target / rel
            tree = ast.parse((base / rel).read_bytes())
            clean = ast.fix_missing_locations(_AnnotationStripper().visit(tree))
            output.parent.mkdir(exist_ok=True, parents=True)
            output.write_text(ast.unparse(clean) + "\n")
        require_tree(uid, target)
        return resolve_spans(base, target)
