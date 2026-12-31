"""No-network replay of every attempted post-arity repair, including abstentions."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from scripts.v31.cost_audit import parse
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import read
from scripts.v31.sentinel_jobs import NAME
from scripts.v31.sentinel_model import gather, results
from scripts.v31.trial_tables import store

STEM = "sentinel_model"


def run(root=None):
    plan = read(NAME)
    answers = gather(plan, root) if root else read(STEM)
    rows = list(results(plan, read("sentinel_proofs"), read("sentinel_rules"), answers, parse()))
    counts = Counter(r["outcome"] for r in rows)
    unique = Counter(r["message_digest"] for r in rows)
    totals = {
        k: sum(r[k] for r in rows)
        for k in (
            "cheap",
            "direct",
            "exhaustive",
            "admitted",
            "conditional_origins",
            "extra_direct",
        )
    }
    if root:
        store(STEM, answers)
    verify_file(PUB / (STEM + ".csv"), rows, bool(root))
    print(len(rows), "requests", len(unique), "distinct messages", dict(counts), totals)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Use assertions and optional private run root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
