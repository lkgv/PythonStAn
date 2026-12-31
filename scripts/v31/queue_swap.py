"""Change one member of a previously observed menu. Keep all native proof checks."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import queue_trace
from scripts.v31.matched import LIMIT
from scripts.v31.native import canonical, write
from scripts.v31.native_report import fingerprint

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    classify_three_valued_reachability,
    discover_unified_entry_roots,
)

TASK = 23
INCOMING = 743
CONTROL = 3258


def choose(h, a, arm):
    assert len(h) == len(a) == LIMIT and arm in ("H", "AO2")
    left, right = map(queue_trace.keys, (h, a))
    assert len(set(left)) == len(set(right)) == LIMIT
    (focus,) = [i for i, q in enumerate(h) if q[1] == INCOMING]
    other = max(i for i, k in enumerate(right) if k not in set(left))
    assert h[focus][3:5] == a[other][3:5] == ["CallCallee", "Callee"]
    assert a[other][1] == CONTROL and left[focus] not in right
    if arm == "H":
        return h, focus, a[other]
    return a, other, h[focus]


def exchange(source, position, alternative, drop):
    assert 0 <= position < len(source)
    assert fingerprint(alternative) not in queue_trace.keys(source)
    return source[:position] + ([] if drop else [alternative]) + source[position + 1 :]


class Treatment(queue_trace.Journal):
    def __init__(self, destination, original, position, other, drop):
        selected = exchange(original, position, other, drop)
        super().__init__(destination, original if drop else selected)
        self.original = original
        self.wanted = selected
        self.position = position
        self.drop = drop

    def routing(self, original):
        native = super().routing(original)

        def select(*args, **kwargs):
            result = native(*args, **kwargs)
            assert self.menu["natural"] == self.original
            if self.drop:
                i = self.position
                result = result[:i] + result[i + 1 :]
                self.menu["selected"] = self.menu["selected"][:i] + self.menu["selected"][i + 1 :]
            assert self.menu["selected"] == self.wanted
            assert len(result) == LIMIT - int(self.drop)
            write(self.destination / "schedule.json", self.menu)
            return result

        return select


def with_final_check(folder, fn):
    def checked(*args, **kwargs):
        raw, out = fn(*args, **kwargs)
        edges = CallGraphClient().extract_call_graph(out, current=True)
        roots = discover_unified_entry_roots(out)
        _, verdicts = classify_three_valued_reachability(out, edges, roots, frozenset())
        write(folder / "verdicts.json", {canonical(k): v.name for k, v in verdicts.items()})
        return raw, out

    return checked


def run(root, dest, arm, variant):
    if arm not in ("H", "AO2") or variant not in ("swap", "drop", "repeat"):
        raise ValueError("Unknown treatment")
    folder = dest / f"{arm}_{variant}"
    folder.mkdir(parents=True, exist_ok=False)
    h, a = (json.loads((dest / t / "schedule.json").read_text())["natural"] for t in ("H", "AO2"))
    if variant == "repeat":
        assert arm == "AO2"
        journal = queue_trace.Journal(folder, h)
    else:
        journal = Treatment(folder, *choose(h, a, arm), variant == "drop")
    audited = with_final_check(folder, queue_trace.calculate)
    with patch.object(queue_trace, "calculate", audited):
        journal.run(TASK, root / str(TASK), arm)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 5:
        raise SystemExit(
            "Use hash seed 0, masked inputs, measurement folder, arm, swap/drop/repeat"
        )
    run(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4])
