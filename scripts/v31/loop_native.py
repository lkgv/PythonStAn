"""Collect label-free default call graphs on the scheduler probes."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from scripts.v31.loop_fixtures import panels
from scripts.v31.profile_snapshot import digest, source_digest

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, canonical_call_pair
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def materialize(root, sources):
    for module, text in sources.items():
        assert module.isidentifier()
        with (root / (module + ".py")).open("x") as f:
            f.write(text)
    return source_digest(root)


def native(sources):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = materialize(root, sources)
        out = DemandDrivenOrchestrator().run_project(folder, enable_local_refine=False)
        raw = CallGraphClient().extract_call_graph(out, current=True)
        assert source_digest(root) == source
    pairs = {canonical_call_pair(e.caller_scope, e.callee_qualname) for e in raw}
    return dict(source=source, inputs=digest(sources), pairs=[list(p) for p in sorted(pairs)])


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False, sort_keys=True)
        f.write("\n")


def run(path):
    if path.exists():
        raise FileExistsError(path)
    data = {}
    for index, (name, sources) in enumerate(panels(), 1):
        assert name not in data
        data[name] = native(sources)
        if index % 10 == 0:
            print("Native examples", index, flush=True)
    save(path, data)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "record" or not __debug__:
        raise SystemExit("Use record and a fresh JSON path")
    run(Path(sys.argv[2]))
