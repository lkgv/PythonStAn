"""Blind callable-instance experiment with identical, frozen proposal inputs."""
from __future__ import annotations

import re
import sys
from dataclasses import replace

from pythonstan.clients_and_eval.library_reachability_v31 import library_views
from scripts.v31.fp_all_functions import all_functions
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_library import library
from scripts.v31.fp_matrix import MAIN, SENSITIVITY, calculate
from scripts.v31.fp_pairs import check
from scripts.v31.fp_policy import dev_config
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, write


def config(initial, treatment, root):
    if treatment == "lexical":
        from pythonstan.frontend.semantic_index_v31 import Lens
        from pythonstan.untrusted_llm.lexical_seed_v31 import LexicalTail
        cfg, seed, advisor, info = initial
        return cfg, LexicalTail(seed, Lens(root)), advisor, info
    if treatment == "original":
        return initial
    if treatment not in ("requested", "exhaustive"):
        raise ValueError(treatment)
    cfg, seed, advisor, info = initial
    plan = replace(cfg.pointer.fixpoint, callable_support=True,
                   enumerate_callable_fields=treatment == "exhaustive")
    return replace(cfg, pointer=replace(cfg.pointer, fixpoint=plan)), seed, advisor, info


def project(out, edges):
    publication = out.pt_solver.settled_publication()
    assert publication is not None
    enlarged = all_functions(out, edges)
    views, names = library_views(out, edges)
    assert out.pt_solver.settled_publication() is publication
    return dict(functions=enlarged, sources={k: len(v) for k, v in names.items()},
                policies={k: {q: v.name for q, v in table.items()} for k, table in views.items()})


def run(arm, uid, mode, folder, treatment):
    if uid not in DEV or arm not in MAIN[2:] + SENSITIVITY or mode not in ("full", "library"):
        raise ValueError((arm, uid, mode))
    if not re.fullmatch("invocation_[a-z0-9_]+", folder):
        raise ValueError("Use a dedicated output directory")
    path = WORK / folder / mode / arm / f"{uid}.json"
    if path.exists():
        raise FileExistsError(path)
    root = MASK / str(uid)
    require_tree(uid, root)
    if mode == "library":
        root = library(uid, root)
    policy = config(dev_config(uid, arm, root, mode), treatment, root)
    raw = calculate(root, uid, arm, policy, project=project)
    check(raw)
    witnesses = raw["projection"]
    assert witnesses["policies"]["closed"] == raw["reach"]["after"]
    for step in ("before", "after"):
        assert raw["reach"][step].items() <= witnesses["functions"][step].items()
    raw["invocation_study"] = treatment
    write(path, raw)
    print(uid, mode, arm, treatment, raw["solver_s"], raw["domain"]["inserted"],
          raw["dispatch"]["owned"], raw["dispatch"]["omitted"], flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("CPython 3.12 and assertions are required")
    run(sys.argv[1], int(sys.argv[2]), *sys.argv[3:])
