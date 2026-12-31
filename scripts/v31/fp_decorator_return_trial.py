"""Apply a proved decorator return filter to the unchanged policy inputs."""
from __future__ import annotations

import sys
from dataclasses import replace
from unittest.mock import patch

from scripts.v31 import fp_callable_trial as dev
from scripts.v31 import fp_decorator_trial as matched
from scripts.v31 import fp_micro_interventions as baseline

NAME = "identity"


def enable(initial):
    cfg, seed, advisor, info = initial
    cfg = replace(cfg, pointer=replace(cfg.pointer, separate_decorator_returns=True))
    return cfg, seed, advisor, info


def observations(out, edges, base=dev.project):
    record = base(out, edges)
    solver = out.pt_solver
    site_map = solver._statement_scopes
    records = []
    for stmt, (uid, name, omitted) in sorted(solver._decorator_projections.items()):
        host = solver._scopes[site_map[stmt]]
        model = solver._scopes[uid]
        origin, = (st for st in host.stmts if st.stmt_id == stmt)
        records.append(dict(application=stmt, line=origin.span.start_line, caller=host.qualname,
                            callee=model.qualname, identity=name, filtered=omitted))
    return dict(record, projections=records)


def run(arm, uid, mode, folder, treatment):
    if treatment != NAME:
        raise ValueError(treatment)
    with patch.object(dev, "config", lambda first, *_: enable(first)), patch.object(
        dev, "project", observations
    ):
        dev.run(arm, int(uid), mode, folder, treatment)


def micro(arm, selected):
    original = baseline.configuration

    def configure(*args):
        return enable(original(*args))

    with patch.object(baseline, "configuration", configure), patch.object(matched, "TREATMENT", NAME):
        matched.run(arm, selected)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise RuntimeError("Use CPython 3.12 and assertions")
    if sys.argv[2] == NAME:
        micro(sys.argv[1], set(sys.argv[3:]))
    else:
        run(*sys.argv[1:])
