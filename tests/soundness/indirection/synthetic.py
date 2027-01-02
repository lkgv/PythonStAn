"""Create native syntax + IR for synthetic unit tests. Parsed, never executed."""

import ast

from pythonstan.frontend import ir_cfg_builder, tac_lowering
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.witness_world_v31 import World
from pythonstan.tcb_core.orchestrator import _opaque_stmt


def build(src):
    if isinstance(src, str):
        src = {"m": src}
    trees = []
    all_units = {}
    builder = ir_cfg_builder.IRAndCFGBuilder(_opaque_stmt, typed_context_protocol=True)
    for mod, text in src.items():
        path = mod.replace(".", "/") + ".py"
        tree = ast.parse(text, path)
        tac = tac_lowering.TACLoweringPass(path).lower_module(tree)
        units, _ = builder.build_module(path, mod, text, tac)
        trees.append((mod, tree, False))
        all_units.update((u.scope_id, u) for u in units)
    lens = Lens.from_trees(trees, {m: "synthetic" for m in src})
    return World(lens, all_units, set())
