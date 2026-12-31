"""Joint bounded, property and speculative rules on the same signed micro input."""
from __future__ import annotations

import sys
from unittest.mock import patch

from scripts.v31 import fp_decorator_trial as matched
from scripts.v31 import fp_micro_interventions as baseline
from scripts.v31.fp_joint_config import NAMES, configure, trace, validate

_config = baseline.configuration
_solve = matched.solve


def solve(root, uid, entry, arm, stage, changes):
    phases = []
    target = ".".join(entry)

    def configuration(root, arm, uid, recipe, changes):
        def build(a):
            return _config(root, a, uid, recipe, changes if a == arm else {})
        return configure(build, arm, matched.TREATMENT, target, False, phases)

    with patch.object(baseline, "configuration", configuration), trace(phases):
        row = _solve(root, uid, entry, arm, stage, changes)
    validate(row, arm, matched.TREATMENT, entry=target)
    return row


def run(arm, name, selected):
    with patch.object(matched, "TREATMENT", name), patch.object(matched, "solve", solve):
        matched.run(arm, selected)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or sys.argv[2] not in NAMES:
        raise RuntimeError("Use ARM joint or joint_scan with CPython 3.12 and assertions")
    run(sys.argv[1], sys.argv[2], set(sys.argv[3:]))
