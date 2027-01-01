"""Read the additional projection obligation during the two offline studies.

The original logger knows only formal and heuristic withdrawal. Reuse it for
every key without an extra obligation. The ordinary client still creates every
record. The independent, exact equality check in type_audit.matched still runs.
"""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest.mock import patch

from scripts.s3 import study_launch
from scripts.v31 import type_audit
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB


class StudyLookup(type_audit.MeasuredLookup):
    def record(self, scope, name, value, incomplete=False):
        if (scope.scope_id, name) not in self.open_keys:
            return super().record(scope, name, value, incomplete)
        row = type_audit._TypeLookup.record(self, scope, name, value, incomplete)
        assert row.has_open_boundary
        closed = self.solved and self.output.pt_solver.is_all_callers_closed(scope.scope_id)
        prior = bool(incomplete or value.omega_open or (not row.inferred_types and not closed))
        self.original.append(replace(row, has_open_boundary=prior))
        self._count(row, prior)
        if not prior:
            self.changes.append(dict(
                site=(row.module, row.lexical_scope, row.var_location),
                heuristic=value.relies_on_heuristic(),
                formal=name in type_audit._param_names(scope) and not closed,
                obligation=True, exact_atoms=len(value.v_exact),
                heuristic_atoms=len(value.v_heur), ports=len(value.omega_open),
            ))
        return row


def signature(tag, calibration):
    assert tag in study_launch.STUDIES and calibration["study"] == tag
    return dict(study=tag, protocol=digest(calibration),
                source=sha256(Path(__file__).read_bytes()).hexdigest(),
                legacy=sha256(Path(type_audit.__file__).read_bytes()).hexdigest())


def lock(tag, base=None):
    path = PUB / f"scale3_{tag}_measurement.json"
    receipt = PUB / f"scale3_{tag}_design.json"
    signed = json.loads(receipt.read_bytes())
    record = signature(tag, signed)
    if base is not None:
        assert json.loads((base / tag / "calibration.json").read_bytes()) == signed
        assert not list((base / tag).glob("*/*/*.json"))
        use(path, record)
        use(base / tag / "measurement.json", record)
    assert json.loads(path.read_bytes()) == record
    print(tag, "projection measurement", record["source"])


def start(base, tag, name):
    expected = signature(tag, json.loads((base / tag / "calibration.json").read_bytes()))
    assert json.loads((base / tag / "measurement.json").read_bytes()) == expected
    with patch.object(type_audit, "MeasuredLookup", StudyLookup):
        study_launch.start(base, tag, name)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12):
        raise ValueError("Use CPython 3.12 with assertions")
    if len(sys.argv) == 4 and sys.argv[1] == "--seal":
        lock(sys.argv[3], Path(sys.argv[2]))
    elif sys.argv[1:] and all(item in study_launch.STUDIES for item in sys.argv[1:]):
        for which in sys.argv[1:]:
            lock(which)
    elif len(sys.argv) == 4 and sys.argv[2] in study_launch.STUDIES:
        start(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    else:
        raise ValueError("Use [--seal] STAGING STUDY [CELL] or a list of studies")
