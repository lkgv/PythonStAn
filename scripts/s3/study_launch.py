"""Run exactly one offline cell of a separately sealed follow-up study."""
from __future__ import annotations

import ast
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import process_time_ns
from unittest.mock import patch

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.options import ContractKind

from scripts.s3 import launch
from scripts.s3.cluster_accounting import Measured
from scripts.v31 import fp_joint_config, s3_solve
from scripts.v31.fp_prepare import use
from scripts.v31.fp_domain import digest
from scripts.v31.native import ROOT
from scripts.v31.s3_design import manifest
from scripts.v31.s3_sources import PANEL

STUDIES = ("s6a", "s6b")


def selected(tag):
    assert tag in STUDIES
    plan = manifest()
    if tag == "s6a":
        plan = {key: v for key, v in plan.items() if v[3] == 200 and
                (v[2] in ("B", "P0", "L") or (v[0] in PANEL and v[2] in ("NoV", "-V")))}
    assert len(plan) == (66 if tag == "s6a" else 286)
    return plan


def adapters():
    return {name: sha256((ROOT / "scripts/s3" / name).read_bytes()).hexdigest()
            for name in ("launch.py", "cluster_accounting.py", "study_launch.py", "study_workers.py")}


def files(base, uid):
    return {kind: sha256((base / "plans" / f"{kind}-{uid}.json").read_bytes()).hexdigest()
            for kind in ("requests", "screen", "votes")}


def eligibility(checker):
    """Observe host eligibility just after each pass, without invoking a proof rule."""
    ctx = checker.ctx
    frames = ctx.s._frames
    rows = []
    for unit in ctx.s._scopes.values():
        requests = ctx.requests(unit, ContractKind.PROPERTY)
        if not requests:
            continue
        i = unit.scope_id
        sites = {q.subject for q in requests}
        ids = []
        for st in unit.stmts:
            if isinstance(st, ir.IRCallStmt):
                subject = ".".join(map(str, _span(st)))
                if subject in sites:
                    ids.append([subject, st.stmt_id, st.stmt_id in unit.compiler_only_dispatch_ids])
        rows.append(dict(scope=unit.qualname, uid=i, sites=ids,
                         signed=ctx.signed(unit.qualname) is unit,
                         sync=isinstance(ck.source(ctx, unit), ast.FunctionDef),
                         framed=i in frames.scopes, clean=i in frames.clean,
                         speculative=i in frames.active, supported=i in frames.supported))
    return sorted(rows, key=lambda r: r["uid"])


@contextmanager
def observe(home, tag, name, target):
    # fp_joint_config calls stage() after the verification clocks have stopped.
    # These reads are inside the outer solve clock and are also timed separately.
    original = fp_joint_config.stage
    snapshots = []

    def read(checker):
        result = original(checker)
        start = process_time_ns()
        rows = eligibility(checker)
        snapshots.append(dict(scopes=rows, read_cpu_ns=process_time_ns()-start))
        return result

    with patch.object(fp_joint_config, "stage", read):
        yield
    path = home / (tag + "_eligibility") / (name.replace(":", "_") + ".json")
    use(path, dict(cell=name, stages=snapshots, file=sha256(target.read_bytes()).hexdigest()))


def start(base, tag, name):
    plan = selected(tag)
    uid, mode, label, cap = plan[name]
    signed = json.loads((base / tag / "calibration.json").read_bytes())
    assert signed["study"] == tag and signed["adapters"] == adapters()
    assert digest(signed["treatments"]) == digest(plan)
    assert signed["inputs"][str(uid)] == files(base, uid)
    assert signed["sources"] == digest(json.loads((base / tag / "source.json").read_bytes()))
    target = s3_solve.filename(base, tag, mode, uid, label, cap)
    if target.exists():
        raise FileExistsError(target)
    if label != "B":
        assert s3_solve.filename(base, tag, mode, uid, "B", 200).is_file()
    observer = patch.object(s3_solve, "Schedule", Measured) if cap == 512 else nullcontext()
    tap = observe(base, tag, name, target) if label == "L" and cap == 200 else nullcontext()
    with observer, tap:
        launch.launch(base, tag, name)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4 or sys.version_info[:2] != (3, 12):
        raise ValueError("Use STAGING STUDY CELL with CPython 3.12 and assertions enabled")
    start(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
