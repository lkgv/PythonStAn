"""Generate per-arm, per-category and case-level tables from the offline signed panel."""
from __future__ import annotations

import csv
import io
import json
import sys

from scripts.v31.fp_micro_scores import ARM, RESULT, VIEWS, choose, summary, verify
from scripts.v31.native_report import PUB


def pct(n, d):
    return round(100 * n / d, 5) if d else None


def metrics(s):
    result = {}
    for prefix in ("", "whole_"):
        tp, fp, fn = (s[prefix + name] for name in ("tp", "fp", "fn"))
        result[prefix + "precision"] = pct(tp, tp + fp)
        result[prefix + "recall"] = pct(tp, tp + fn)
        result[prefix + "f1"] = pct(2 * tp, 2 * tp + fp + fn)
    return dict(**s, **result)


def tables(cases):
    categories = sorted({c["category"] for c in cases})
    for cohort in ("all", *categories):
        rows = cases if cohort == "all" else [c for c in cases if c["category"] == cohort]
        for arm in ARM:
            rec = summary(rows, arm)
            for kind in VIEWS:
                yield dict(cohort=cohort, arm=arm, view=kind, cases=len(rows),
                           **metrics(rec["views"][kind]))


def delta(cases, a, b, view):
    for item in cases:
        x, y = choose(item, a), choose(item, b)
        old, new = x["views"][view], y["views"][view]
        convert = lambda v: set(map(tuple, v))
        for key, labels in (("missing", ("recovered", "lost")), ("extra", ("pruned", "added"))):
            lhs, rhs = convert(old[key]), convert(new[key])
            for differences, label in zip((lhs - rhs, rhs - lhs), labels, strict=True):
                for u, v in sorted(differences):
                    yield dict(reference=a, treatment=b, view=view, case=item["uid"],
                               change=label, caller=u, callee=v)


def changes(rows):
    for a, b in (("P0", "L"), ("L", "signature"), ("P0", "C0"), ("L", "CL"),
                 ("-A", "L"), ("-V", "L"), ("-O", "L")):
        for view in VIEWS:
            yield from delta(rows, a, b, view)


def use(name, rows, record):
    items = list(rows)
    content = io.StringIO()
    writer = csv.DictWriter(content, fieldnames=list(items[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(items)
    dest = PUB / ("coupled_micro_" + name + ".csv")
    if record:
        dest.write_text(content.getvalue())
    assert content.getvalue() == dest.read_text()


def check(cases, record=False):
    verify(cases)
    use("views", tables(cases), record)
    use("safety", (dict(arm=a, **summary(cases, a)["counts"]) for a in ARM), record)
    use("changes", changes(cases), record)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    check(json.loads(RESULT.read_text()), sys.argv[1:] == ["--record"])
