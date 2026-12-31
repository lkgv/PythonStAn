"""Run the speculative decorator control. No model access or result-dependent choices."""
from __future__ import annotations

import sys
from dataclasses import replace
from unittest.mock import patch

from scripts.v31 import fp_decorator_trial as matched
from scripts.v31 import fp_micro_interventions as baseline

NAME = "rebound"


def enable(initial):
    cfg, seed, advisor, info = initial
    p = cfg.pointer
    if p.fixpoint is not None:
        cfg = replace(cfg, pointer=replace(p, fixpoint=replace(p.fixpoint, decorated_seeds=True)))
    return cfg, seed, advisor, info


def run(arm, selected):
    original = baseline.configuration

    def configure(*args):
        return enable(original(*args))

    with patch.object(baseline, "configuration", configure), patch.object(matched, "TREATMENT", NAME):
        matched.run(arm, selected)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or sys.argv[2] != NAME:
        raise RuntimeError("Run ARM rebound with CPython 3.12 and assertions")
    run(sys.argv[1], set(sys.argv[3:]))
