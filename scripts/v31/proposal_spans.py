"""Recover the statement coordinate for each locked masked call using the native IR.

This mapping uses public source, the locked opaque ticket keys, and no runtime labels.
It includes all call instructions at that span, before the open-anchor filter.
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from scripts.v3.arms import configuration
from scripts.v31.input_audit import require_tree
from scripts.v31.matched import LIMIT
from scripts.v31.native import DEV, mask, write
from scripts.v31.native_report import PUB
from scripts.v31.replay_receiver import DECISIONS

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import ir_nodes as ir, orchestrator as core
from pythonstan.untrusted_llm.native_links_v31 import full_span, ir_span

RECEIPT = PUB / "proposal_spans.json"


def statements(path):
    cfg = configuration("H", LIMIT)
    events = core._Telemetry(
        core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
    )
    project, *_ = core._frontend(str(path.resolve()), events, cfg.pointer, cfg.ai)
    symbols = project.sym_index
    mapping = defaultdict(list)
    generators = {}
    for sid in symbols.scope_ids_in_project():
        unit = symbols.get_scope_unit(sid)
        for inst in unit.stmts:
            if isinstance(inst, ir.IRCallStmt):
                at = ir_span(unit.qualname, inst)
                mapping[at].append(inst.stmt_id)
                if inst.func_var == "$opaque_GeneratorExp":
                    generators[at] = inst.stmt_id
    return mapping, generators


def diagnostic(at, instructions, generators):
    name, line, col, end, offset = at
    matches = []
    for pos, items in instructions.items():
        if pos[0].startswith(name + ".<locals>.") and pos[1:] == at[1:]:
            matches.append(dict(scope=pos[0], statements=sorted(items)))
    enclosing = [
        stmt
        for (host, first, left, last, right), stmt in generators.items()
        if host == name and (first, left) <= (line, col) and (last, right) >= (end, offset)
    ]
    return dict(nested=matches, opaque_generator=sorted(enclosing))


def coordinates(path, locked):
    lens = Lens(path, legacy_locations=True)
    assert lens.digest == locked["source"]
    indexed = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    assert len(indexed) == len(lens.calls)
    ir_by_span, generators = statements(path)
    rows = {}
    for proposal in locked["offers"]:
        key = proposal["key"]
        call = indexed[key]
        name, line, col, end, offset = full_span(call.host.name, call.node)
        span = (name, line, col, end, offset)
        assert key not in rows
        rows[key] = dict(
            scope=name,
            line=line,
            column=col,
            end_line=end,
            end_column=offset,
            statements=sorted(ir_by_span.get(span, ())),
        )
        if not rows[key]["statements"]:
            rows[key]["outside"] = diagnostic(span, ir_by_span, generators)
    return rows


def collect(parent=None):
    inputs = json.loads(DECISIONS.read_text())
    result = {}
    for uid in DEV:
        root = parent / str(uid) if parent else mask(uid)
        require_tree(uid, root)
        result[str(uid)] = rows = coordinates(root, inputs[str(uid)])
        print(
            uid,
            len(rows),
            "sites",
            sum(len(r["statements"]) == 1 for r in rows.values()),
            "one call instruction",
            flush=True,
        )
    return result


def run():
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0":
        raise SystemExit("Enable assertions with PYTHONHASHSEED=0")
    if len(sys.argv) == 3:
        write(Path(sys.argv[2]), collect(Path(sys.argv[1])))
    elif len(sys.argv) == 1:
        assert collect() == json.loads(RECEIPT.read_text())
    else:
        raise SystemExit("Optional path to masked projects and destination")


if __name__ == "__main__":
    run()
