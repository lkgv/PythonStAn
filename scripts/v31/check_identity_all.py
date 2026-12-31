"""Check the extra observer against the pinned ordinary type and exit measurements."""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

from pythonstan.clients_and_eval.dynamic_truth_tracer import _lexical_scope
from pythonstan.clients_and_eval.runtime_identity import RuntimeIdentity
from scripts.v31.identity_audit import erase
from scripts.v31.native import DEV
from scripts.v31.native_report import PUB
from scripts.v31.runtime_witness import captures_for, rows, summary


def evidence(captures, phase="passed"):
    """Retain every interpretation of the same observed type at one coordinate."""
    per_site = defaultdict(set)
    for raw in captures:
        for mod, scope, _, var, info, _ in rows(raw, "types", phase):
            label, *fields = info
            obj = RuntimeIdentity(*fields)
            per_site[(mod, _lexical_scope(scope), var), label].add(obj)
    return {
        k: frozenset(v) for k, v in per_site.items()
        if any(t.is_class or t.file_label for t in v)
    }


def verify(folder):
    old = {r["uid"]: r["captures"] for r in json.loads((PUB / "runtime_witness.json").read_text())}
    for uid in DEV:
        captures = captures_for(folder, uid)
        for raw, prior in zip(captures, old[uid], strict=True):
            observed = summary(erase(raw))
            for key in ("uid", "revision", "pytest", "kind", "status", "collected", "outcomes"):
                assert observed[key] == prior[key], (uid, key)
            proof = evidence([raw], "all")
            print(
                uid, raw["kind"], "same raw digest", observed["digest"] == prior["digest"],
                "class sites", sum(any(t.is_class for t in v) for v in proof.values()),
                "test path sites", sum(any(t.file_label for t in v) for v in proof.values()),
                flush=True,
            )


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Provide a capture directory and enable assertions")
    verify(Path(sys.argv[1]))
