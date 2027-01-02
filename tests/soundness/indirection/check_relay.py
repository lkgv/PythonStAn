"""Check source anchors, operation types, and reproducibility without any observation access."""

from __future__ import annotations

import ast
from collections import Counter

from pythonstan.tcb_core import ir_nodes as ir, ir_ops
from pythonstan.tcb_core.gates.proof_index_v31 import _span

TYPES = {
    "define": (ir.IRFuncDef,),
    "lexical-owner": (ir.IRFuncDef,),
    "capture": (ir.IRFuncDef,),
    "alias": (ir.IRCopyVar,),
    "class": (ir.IRClassDef,),
    "return": (ir.IRReturnStmt,),
    "import": (ir.IRImportStmt,),
    "allocate": (ir.IRAllocObj, ir.IRCallStmt),
    "attach": (ir.IRStoreAttr,),
    "install": (ir.IRStoreAttr,),
    "store": (ir.IRStoreAttr,),
    "retention-filter": (ir.IRStoreAttr,),
    "index": (ir.IRLoadSubscr,),
    "iterator": (ir_ops.IRUnaryOp,),
    "iterate": (ir_ops.IRUnaryOp,),
    **{
        name: (ir.IRLoadAttr, ir.IRCallStmt)
        for name in ("member", "field", "installed-read", "wrapped-read", "module", "resolve")
    },
    **{
        name: (ir.IRCallStmt,)
        for name in (
            "metadata",
            "metadata-apply",
            "partial",
            "apply",
            "new",
            "bind",
            "open-bind",
            "assume-empty",
            "call",
            "formal",
            "receiver",
            "append",
            "retain-append",
            "construct",
            "descriptor",
            "unpack",
            "unchanged-if-skipped",
            "wraps",
        )
    },
}
FAMILY = {
    "listeners": {"append", "iterate"},
    "wrapped": {"wrapped-read"},
    "partial": {"partial"},
    "closure": {"capture"},
    "wrapper-forward": {"capture", "formal", "apply"},
    "installed": {"installed-read"},
    "returned": {"return"},
    "argument": set(),
    "decorated-name": {"apply"},
}


def check(world, records, anchors=None):
    calls = {
        (module, _span(n))
        for module, tree in world.lens.modules.items()
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    seen = set()
    op_counts = Counter()
    for row in records:
        site = row["statement"]
        unit, st = world.layout[site]
        target = row["target"]
        point = (unit.qualname, site, target)
        assert point not in seen
        seen.add(point)
        assert isinstance(st, ir.IRCallStmt)
        assert unit.qualname == row["caller"] and tuple(row["span"]) == _span(st)
        assert (unit.module_qualname, _span(st)) in calls
        assert site not in unit.compiler_only_dispatch_ids
        assert len(world.keys[target]) == 1
        path = [tuple(x) for x in row["path"]]
        symbols = {s for op, _, s in path if op == "define"}
        assert target in symbols
        assert path[-1] == ("call", site, target)
        ops = {op for op, _, _ in path}
        assert FAMILY[row["family"]] <= ops
        assert row["level"] == ("structural" if row["gaps"] else "provenance")
        if row["family"] == "argument":
            assert "formal" in ops or "index" in ops
        if row["level"] == "provenance":
            assert ("bind", site, target) in path
            assert not ops & {"open-bind", "assume-empty", "lexical-owner", "unchanged-if-skipped"}
        if row["family"] == "wrapped":
            assert ops & {"attach", "metadata"}
        for op, where, symbol in path:
            owner, node = world.layout[where]
            assert op in TYPES and isinstance(node, TYPES[op]), (op, type(node).__name__)
            assert where not in owner.compiler_only_dispatch_ids
            if anchors is not None:
                saved = anchors[str(where)]
                assert (saved[0], saved[1], tuple(saved[2])) == (
                    owner.qualname,
                    type(node).__name__,
                    _span(node),
                )
            if op == "define":
                assert world.units[node.child_scope_id].qualname == symbol
            elif op == "capture":
                assert symbol in world.units[node.child_scope_id].free_vars
            elif op == "alias":
                assert node.target == symbol
            elif op == "iterate":
                assert node.op.name == "ITER_NEXT"
            elif op == "iterator":
                assert node.op.name == "ITER_INIT"
            elif op in ("append", "retain-append"):
                writes = world.binding.get((owner.scope_id, node.func_var), ())
                assert len(writes) == 1 and isinstance(writes[0], ir.IRLoadAttr)
                assert writes[0].attr_name in ("append", "add")
            elif op in ("store", "attach", "install", "retention-filter"):
                assert node.attr_name == symbol
            elif op == "return":
                assert owner.qualname == symbol
            op_counts[op] += 1
    return op_counts
