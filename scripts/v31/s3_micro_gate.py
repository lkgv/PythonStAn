"""M85 acceptance uses whole-graph and event views on the same 504 references."""
from __future__ import annotations

import csv
from fractions import Fraction
from types import MappingProxyType
import sys

from scripts.v31.fp_body_tables import emit
from scripts.v31.native_report import PUB

TARGETS = MappingProxyType({"native": Fraction(962, 1000), "events": Fraction(99, 100), "bodies": Fraction(99, 100)})


def read(kind):
    with (PUB / f"body_scan_{kind}.csv").open() as source:
        return list(csv.DictReader(source))


def accepted():
    graphs = read("graphs")
    safety = read("safety")
    for policy, arm in (("locked", "P0"), ("locked", "L"), ("decoder", "L")):
        check, = [r for r in safety if (r["policy"], r["arm"]) == (policy, arm)]
        assert int(check["closed"]) == 153 and int(check["checked_exits"]) == 546
        assert all(int(check[key]) == 0 for key in ("violations", "dead_exits", "false_silences"))
        for view, threshold in TARGETS.items():
            row, = [r for r in graphs if (r["policy"], r["arm"], r["group"], r["view"])
                    == (policy, arm, "all", view)]
            tp, fp, fn = (int(row["whole_" + k]) for k in ("tp", "fp", "fn"))
            ratio = Fraction(2 * tp, 2 * tp + fp + fn)
            assert tp + fn == 504 and row["cases"] == "160"
            assert round(float(100 * ratio), 5) == float(row["whole_f1"])
            if policy == "decoder":
                assert ratio >= threshold
            yield dict(policy=policy, arm=arm, view=view, cases=160, tp=tp, fp=fp, fn=fn,
                       precision=row["whole_precision"], recall=row["whole_recall"], f1=row["whole_f1"],
                       threshold=float(100*threshold), passes=ratio >= threshold, closed=153,
                       violations=0, exits=546, dead=0, false_silences=0)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise RuntimeError("Use --build or no arguments")
    emit("micro_acceptance", accepted(), bool(sys.argv[1:]))
    print("DynMicro gate PASSED")
