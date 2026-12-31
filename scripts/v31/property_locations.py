"""Map a stripped self read back to its original span for independent scoring only."""

from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

from scripts.v3.arms import configuration
from scripts.v31.input_audit import files, pins, require
from scripts.v31.isolated_source import verify
from scripts.v31.matched import LIMIT
from scripts.v31.native import ROOT, canonical
from scripts.v31.pilot_sites import observations
from scripts.v31.site_alignment import ANCHORS, trace

from pythonstan.clients_and_eval.masked_type_evaluator import _AnnotationStripper
from pythonstan.tcb_core import ir_nodes as ir, orchestrator as core


def coordinates(n):
    return n.lineno, n.end_lineno, n.col_offset, n.end_col_offset


def reads(source, masked):
    old = ast.fix_missing_locations(_AnnotationStripper().visit(ast.parse(source)))
    live = ast.parse(masked)
    if ast.dump(old) != ast.dump(live):
        return {}
    spans = {}
    counts = Counter()
    for a, b in zip(ast.walk(old), ast.walk(live), strict=True):
        if not isinstance(b, ast.Attribute) or not isinstance(b.ctx, ast.Load):
            continue
        if not isinstance(b.value, ast.Name) or b.value.id != "self":
            continue
        key = coordinates(b), b.attr
        counts[a.lineno, b.attr] += 1
        spans[key] = coordinates(a) if key not in spans else None
    return {k: (v, counts[v[0], k[1]]) for k, v in spans.items() if v is not None}


def positions(source, mask):
    cfg = configuration("H", LIMIT)
    log = core._Telemetry(core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder())
    project, *_ = core._frontend(str(mask.resolve()), log, cfg.pointer, cfg.ai)
    idx = project.sym_index
    found = {}
    seen = {}
    for sid in idx.scope_ids_in_project():
        scope = idx.get_scope_unit(sid)
        for r in scope.stmts:
            if not isinstance(r, ir.IRLoadAttr) or r.base_var != "self":
                continue
            f = Path(scope.file_path)
            name = f.relative_to(mask.resolve()) if f.is_absolute() else f
            assert ".." not in name.parts
            if name not in seen:
                seen[name] = reads((source / name).read_bytes(), (mask / name).read_bytes())
            pos = r.span
            current = (pos.start_line, pos.end_line, pos.start_col, pos.end_col)
            pair = seen[name].get((current, r.attr_name))
            assert r.stmt_id not in found
            found[int(r.stmt_id)] = (canonical(scope.qualname), r.attr_name, current, pair)
    return found


def events(uid, directory):
    if uid in ANCHORS:
        return trace(uid), None
    path = directory / "peer" / "pilot" / str(uid) / "evidence.json"
    data = json.loads(path.read_text())
    assert data["uid"] == uid and data["exit"] == 0
    assert not any(k.endswith("_failed") for k in data["outcomes"])
    lines, spans, _ = observations(data)
    return lines, spans


def evidence(row, locations, lines, spans):
    caller, member, mask, entry = locations[row["stmt"]]
    assert (caller, member, mask[0]) == (canonical(row["caller"]), row["member"], row["line"])
    if entry is None:
        return dict(original=None, same_member_reads=None, line_hit=None, span_hit=None)
    original, reads_on_line = entry
    target = canonical(row["callee"])
    same = target in lines.get((caller, original[0]), ())
    hit = None if spans is None else target in spans.get((caller, original), ())
    assert not hit or same
    return dict(
        original=list(original), same_member_reads=reads_on_line, line_hit=same, span_hit=hit
    )


def prepare(uid, directory):
    source = ROOT / "inputs" / "projects" / str(uid)
    mask = directory / "isolated" / str(uid) / "source"
    require(uid, pins()[uid], files(source))
    verify(mask, uid)
    return positions(source, mask), *events(uid, directory)
