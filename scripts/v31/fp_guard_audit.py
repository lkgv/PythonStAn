"""Validate conditional guards separately from discharge at native entry sites."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.caller_guard_v31 import Refused, inspect
from pythonstan.tcb_core.options import FixpointPlan
from scripts.v31.fp_decisions import index, load
from scripts.v31.fp_directory import MASK
from scripts.v31.input_audit import require_tree
from scripts.v31.native import write
from scripts.v31.native_report import PUB
from tests.soundness.test_caller_guard import PAIR, SCALAR, ask
from tests.soundness.test_verified_dispatch import report, solve

OUT = PUB / "caller_guards.json"


def inspect_row(lens, t, v):
    server, caller = t["scope"], t["related"][0]
    out = dict(server=server, caller=caller, index=v["index"])
    try:
        _, flags = inspect(lens.defs[server].node, lens.defs[caller].node,
                           v["formal"], v["index"], v["sentinel"])
        return dict(**out, conditional=True, assumptions=flags)
    except Refused:
        return dict(**out, conditional=False, assumptions=None)


def guards():
    votes = load()
    for uid, rows in index()["projects"].items():
        tasks = [r for r in rows["rows"] if r.get("task", {}).get("kind") == "sentinel"]
        if tasks:
            root = MASK / uid
            require_tree(int(uid), root)
            lens = Lens(root)
            for r in tasks:
                yield inspect_row(lens, r["task"], votes[r["request"]])


def trial(path, text, index, local):
    control = solve(path, text, FixpointPlan(stage_one=False), local)
    before, prior, _ = report(control)
    out = solve(path, text, ask(index), local)
    native, public, links = report(out)
    [(ident, _, edge)] = links
    assert edge.callee_qualname == "example.Box.act"
    s = out.pt_solver
    s.invalidate_certificate(ident)
    assert s.settled_publication() is not None and not list(s.contracts.supported_edges(s))
    return dict(index=index, local=local, target=edge.callee_qualname,
                native_added=sorted(native - before), exported_added=sorted(public - prior),
                native_removed=sorted(before - native), exported_removed=sorted(prior - public),
                withdrawn=True)


def examples():
    with TemporaryDirectory() as folder:
        for local in (False, True):
            for text, i in ((SCALAR, -1), (PAIR, 1)):
                yield trial(Path(folder), text, i, local)


def run(record):
    probes = json.loads(json.dumps(list(examples())))
    if record:
        write(OUT, dict(examples=probes, conditional=list(guards())))
    obj = json.loads(OUT.read_text())
    assert obj["examples"] == probes
    rows = obj["conditional"]
    assert len(rows) == 8 and sum(r["conditional"] for r in rows) == 7
    assert sum(bool(r["assumptions"]) for r in rows) == 4
    print("Source guards", len(rows), "conditional", 7, "omitted flags", 4)
    for r in probes:
        print(r["local"], r["index"], "new native", r["native_added"],
              "new exports", r["exported_added"])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    run(sys.argv[1:] == ["--record"])
