"""Minimal live native reproduction of the receiver failure, entirely offline."""

from __future__ import annotations

import tempfile
from pathlib import Path

from scripts.v31.receiver_trials import evidence

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed

EXAMPLE = """class Writer:
    def send(self, payload):
        return payload

def invoke(receiver):
    return receiver.send("example")
"""


def analyze(root, rule, *, closed=False, source=EXAMPLE):
    (root / "example.py").write_text(source)
    lens = Lens(root)
    (call,) = [c for c in lens.calls.values() if c.requested == "send"]
    seeds = LinkedSeed(lens, [(call, "example.Writer.send", closed)], binding=rule, limit=1)
    out = DemandDrivenOrchestrator().run_project(
        str(root), enable_local_refine=False, seed_injector=seeds
    )
    report = evidence(out, seeds, rule)
    records = TypeInferenceClient().extract_project_types(out, current=True)
    types = {r.var_location: r for r in records if r.lexical_scope == "Writer.send"}
    return seeds, out, report, types


def verify(root):
    snapshots = []
    for mode in ("plain", "seen", "coarse"):
        injector, out, report, types = analyze(root, mode)
        snapshots.append(injector.decisions)
        (spec,) = report["items"]
        if mode == "plain":
            # The native path now rejects the formerly unbound argument shift
            # before transfer. The original runner remains available at M48.
            assert not spec["raw"] and spec["action"] == "IR requires method binding"
            assert not spec["kind"] and not spec["anchor_closed"]
            assert out.activation_counters.open_seed_accepted == 0
        if mode == "seen":
            assert not spec["raw"] and spec["action"] == "receiver refused"
        if mode == "coarse":
            assert spec["raw"] == ["HeuristicSeed"] and not spec["errors"]
            assert spec["kind"] == ["BoundMethod"]
            assert not spec["anchor_closed"] and spec["ports"] > 0
            assert not spec["target_closed"] and out.activation_counters.open_seed_accepted == 1
            assert types["payload"].inferred_types == ("builtins.str",)
            assert all(x.has_open_boundary for x in types.values())
        print("Receiver check", mode, spec["action"], spec["raw"], spec["errors"])
    assert snapshots[0] == snapshots[1] == snapshots[2]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use Python with assertions enabled")
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder))
