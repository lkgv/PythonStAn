"""Export only aggregate safety tables and sanitized source locations."""

import json
import shutil
from collections import Counter

from scripts.v31.native import ART, NAMES, write
from scripts.v31.profile import csv_rows

PUB = ART / "public"


def guard_report():
    PUB.mkdir(parents=True, exist_ok=True)
    raw = ART / "stage2/guard"
    rows = []
    totals = {}
    for cohort, n in [("macro", 6), ("micro", 160)]:
        files = sorted((raw / cohort).glob("*.json"))
        if len(files) != n:
            raise ValueError("Incomplete safety run")
        count = Counter()
        for p in files:
            rec = json.loads(p.read_text())
            project = NAMES[int(p.stem)] if cohort == "macro" else p.stem
            left, right = rec["before"], rec["after"]
            assert left["checked"] == right["checked"] and left["universe"] == right["universe"]
            assert (
                left["negatives"] - right["negatives"]
                == right["unknown"] - left["unknown"]
                == len(rec["withdrawals"])
            )
            d = dict(
                universe=left["universe"],
                trace_aligned=left["checked"],
                negative_before=left["negatives"],
                negative_after=right["negatives"],
                false_before=len(left["false_silences"]),
                false_after=len(right["false_silences"]),
                unknown_before=left["unknown"],
                unknown_after=right["unknown"],
                withdrawn=len(rec["withdrawals"]),
            )
            count.update(d)
            rows.append(dict(cohort=cohort, project=project, **d))
        totals[cohort] = dict(count)
    write(PUB / "guard_totals.json", totals)
    csv_rows(PUB / "guard.csv", rows)
    for file in ("native_metrics.csv", "native_failures.csv", "anatomy.json"):
        shutil.copyfile(ART / "stage0" / file, PUB / file)
    print(totals)


if __name__ == "__main__":
    guard_report()
