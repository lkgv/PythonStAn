"""Trace potential implicit returns in S2R without editing an input or prediction.

One record per distinct production return with an observed NoneType exclusion.
The offline checker traverses a released projection of the three-channel CFG.
A path witnesses possibility in the CFG. It does not establish which path ran.
"""
from __future__ import annotations

from collections import defaultdict, deque
from hashlib import sha256
import json
import sys

from pythonstan.clients_and_eval import exact_type_proj as proj
from pythonstan.frontend import ir_cfg_builder, tac_lowering
from pythonstan.graph.cfg_model import EdgeChannel
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.orchestrator import _opaque_stmt, load_lexically_validated_source
from scripts.v31.fp_directory import MASK
from scripts.v31.fp_domain import digest
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from scripts.v31.s3_panel import locked, module
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_tables import collect, emit

FILE = PUB / "scale3_exception_paths.json"
ORDINARY = frozenset({"Norm"})
REJOIN = frozenset({"Norm", "LoopBack", "Exc"})


def targets(groups):
    cases = defaultdict(list)
    for group in groups:
        if group["uid"] not in PANEL:
            continue
        for r in group["arms"]:
            if r["k"] != 200 or r["label"] in ("C0", "CL"):
                continue
            for f in r["views"]["Production"]["flags"]:
                mod, scope, slot = f["site"]
                if slot == "<return>" and f["state"] == "closed" and "NoneType" in f["missed"]:
                    cases[(r["uid"], mod, scope)].append([r["mode"], r["label"], r["receipt"]])
    return {k: sorted(v) for k, v in sorted(cases.items())}


def graph_for(unit, cfg):
    by_id = {s.stmt_id: s for s in unit.stmts}
    explicit = {(k,): None for k, s in by_id.items() if isinstance(s, ir.IRReturnStmt)}
    nodes = []
    for block in cfg.blocks:
        last = block.stmts[-1:]
        stmt = by_id[last[0]] if last else None
        nodes.append([block.block_id, type(stmt).__name__ if stmt else "", stmt.span.start_line if stmt else 0,
                      last in explicit, [[e.dst, e.channel.value] for e in cfg.succs(block.block_id)]])
    value = proj.has_implicit_none_fallthrough(cfg, explicit)
    return dict(entry=cfg.entry_block, normal=cfg.normal_exit_block, uncaught=cfg.uncaught_exc_exit_block,
                nodes=nodes, projector_normal=value)


def module_graph(path, mod, scope):
    loaded = load_lexically_validated_source(str(path), mod)
    lower = tac_lowering.TACLoweringPass(str(path)).lower_module(loaded.ast_tree)
    front = ir_cfg_builder.IRAndCFGBuilder(_opaque_stmt, typed_context_protocol=True)
    units, cfgs = front.build_module(str(path), mod, loaded.source_code, lower)
    [(unit, cfg)] = [(u, g) for u, g in zip(units, cfgs, strict=True) if u.qualname == mod + "." + scope]
    assert unit.scope_id == cfg.scope_id
    return graph_for(unit, cfg)


def acquire(uid, mod, scope, references):
    lock = locked(uid)
    [source] = [key for key in lock if module(key) == mod]
    path = MASK / str(uid) / source
    assert sha256(path.read_bytes()).hexdigest() == lock[source]
    graph = module_graph(path, mod, scope)
    return dict(uid=uid, module=mod, scope=scope, source=source, masked=lock[source], references=references,
                graph=graph, checksum=digest(graph))


def trace(graph, allowed):
    """Breadth-first search stopping before any explicit return or uncaught exception."""
    nodes = {row[0]: row[1:] for row in graph["nodes"]}
    assert len(nodes) == len(graph["nodes"])
    todo = deque([(graph["entry"], [])])
    seen = {graph["entry"]}
    while todo:
        node, route = todo.popleft()
        if node == graph["normal"]:
            return route
        kind, line, explicit, edges = nodes[node]
        assert explicit == (kind == "IRReturnStmt")
        if explicit or node == graph["uncaught"]:
            continue
        for child, channel in edges:
            assert child in nodes and channel in {item.value for item in EdgeChannel}
            if child not in seen and channel in allowed:
                todo.append((child, route + [[node, kind, line, channel, child]]))
                seen.add(child)
    return None


def explain(record):
    graph = record["graph"]
    assert digest(graph) == record["checksum"]
    assert module(record["source"]) == record["module"]
    normal = trace(graph, ORDINARY)
    assert (normal is not None) == graph["projector_normal"]
    loops = trace(graph, ORDINARY | {"LoopBack"})
    resolved = trace(graph, REJOIN)
    extra = resolved is not None and loops is None
    transitions = [row[2] for row in resolved or [] if row[3] == "Exc"]
    if extra:
        assert transitions
    return dict(uid=record["uid"], module=record["module"], scope=record["scope"],
                occurrences=len(record["references"]), blocks=len(graph["nodes"]),
                explicit_returns=sum(n[3] for n in graph["nodes"]), via_normal=normal is not None,
                via_normal_loop=loops is not None, via_handled=extra,
                shortest_steps=len(resolved) if resolved is not None else None,
                exception_lines=json.dumps(transitions), graph=record["checksum"])


def release(groups, build):
    cases = targets(groups)
    if build:
        write(FILE, [acquire(*k, v) for k, v in cases.items()])
    results = json.loads(FILE.read_bytes())
    assert len(results) == len(cases)
    assert {(r["uid"], r["module"], r["scope"]): r["references"] for r in results} == cases
    emit("exception_paths", map(explain, results), build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    release(collect(), bool(sys.argv[1:]))
