"""Make project-level tables from paired receipts. Ratios are computed after pooling counts."""
from __future__ import annotations

import csv
import io
import math
import sys
from collections import Counter
from itertools import product
from types import MappingProxyType

from scripts.v31.fp_dev_receipts import MAIN, PUBLIC, SENSITIVITY, SIX, VIEWS, study

SCOPES = ("Production", "All", "Library")
GROUPS = MappingProxyType({
    "Anchor-3": frozenset((23, 41, 46)),
    "Other-3": frozenset((15, 17, 28)),
    "Dev-6": frozenset((15, 17, 23, 28, 41, 46)),
    "Without Arrow": frozenset((15, 17, 28, 41, 46)),
})


def numeric(dst, prefix, record):
    out = {prefix + k: int(v) if isinstance(v, bool) else v for k, v in record.items()
           if isinstance(v, (int, float))}
    assert not (dst.keys() & out.keys())
    dst.update(out)


def line(r, view, a):
    arm = r["arms"][a]
    g, u = r["direct"][view][a], arm["resources"]
    t = arm["types"]["types"]
    reach = arm["reach"]["combined"]
    verdict = reach[reach["current"]]
    result = {}
    numeric(result, "", g["graph"])
    numeric(result, "current_", g["cpython"])
    numeric(result, "delta_", g["change"])
    numeric(result, "seeds_", g["seeds"])
    for tag in ("joint", "client_only", "linked", "dual", "raw"):
        numeric(result, tag + "_", g["support"][tag])
        numeric(result, "current_" + tag + "_", g["checked"][tag])
    for h in ("3", "5"):
        numeric(result, "h" + h + "_", g["paths"][h])
    numeric(result, "type_", t["summary"][view])
    numeric(result, "former_", t["states"])
    numeric(result, "legacy_", arm["types"]["legacy"]["summary"][view])
    numeric(result, "neg_", verdict)
    numeric(result, "pre_", reach["before"])
    numeric(result, "post_", reach["after"])
    numeric(result, "budget_", u["timing"])
    numeric(result, "frame_", u["frames"])
    numeric(result, "gate_", u["contracts"])
    numeric(result, "global_", u["global_steps"] or {})
    numeric(result, "run_", u)
    if a in r["panel"]:
        for tag, cell in r["panel"][a]["stages"].items():
            numeric(result, "panel_" + tag + "_", cell)
    if "named_arguments" in arm["types"]:
        p = arm["types"]["named_arguments"]
        numeric(result, "exposed_", p["summary"][view])
        result.update(external=len(t["external"]), wider_flags=p["withdrawals"])
    result.update(lines=g["lines"], width=g["total_width"], intersection=g["observed_joint"],
                  current_seen=r["measured_sites"], either_seen=r["either_sites"])
    return result


def cells(rows):
    data = {}
    for r in rows:
        for view in VIEWS[r["mode"]]:
            scope = view if r["mode"] == "full" else "Library"
            for a in r["arms"]:
                data[scope, r["uid"], a] = line(r, view, a)
    return data


def table(data):
    columns = sorted({key for row in data.values() for key in row})
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["scope", "uid", "arm"] + columns)
    for coord, d in sorted(data.items()):
        writer.writerow([*coord, *(d.get(k, "") for k in columns)])
    return output.getvalue()


def aggregate(data, scope, group, arm):
    result = Counter()
    for uid in sorted(group):
        result.update(data[scope, uid, arm])
    return result


def rates(x):
    assert 0 < x["hits"] <= min(x["observed"], x["exports"])
    return 100*x["hits"]/x["observed"], 100*x["hits"]/x["exports"]


def comparison(x, y):
    rx, px = rates(x)
    ry, py = rates(y)
    return (y["hits"]-x["hits"], y["exports"]-x["exports"], y["exact_hits"]-x["exact_hits"],
            y["joint_hits"]-x["joint_hits"], ry-rx, py-px)


def resample(data, scope, group):
    """All ordered bootstrap draws with replacement. Each unit is a whole paired project."""
    members = sorted(group)
    panel = [[tuple(data[scope, uid, a][k] for k in ("hits", "observed", "exports", "exact_hits", "joint_hits"))
              for uid in members] for a in ("P0", "L")]
    for draw in product(range(len(group)), repeat=len(group)):
        left, right = (tuple(map(sum, zip(*(x[j] for j in draw)))) for x in panel)
        assert left[1] == right[1]
        yield (100*(right[0]-left[0])/left[1], 100*(right[0]/right[2]-left[0]/left[2]),
               right[3]-left[3], right[4]-left[4])


def limits(values):
    ordered = sorted(values)
    n = len(ordered)
    return (ordered[math.ceil(0.025*n)-1], ordered[math.ceil(0.975*n)-1],
            sum(v > 0 for v in ordered), n)


def overview(data):
    for scope in SCOPES:
        print(scope)
        for group, members in GROUPS.items():
            x, y = (aggregate(data, scope, members, a) for a in ("P0", "L"))
            print(group, *comparison(x, y))
        series = zip(*resample(data, scope, GROUPS["Dev-6"]))
        print("95% paired intervals and positive draws", *map(limits, series))


def main(args):
    if not __debug__ or not set(args) <= {"--build", "--extended"}:
        raise SystemExit("Use --build for the measured inputs or --extended for the completed grid")
    extended = "--extended" in args
    name = "dev_extended" if extended else "dev_primary"
    folder = ("extended" if extended else "primary74") if "--build" in args else None
    data = cells(study(name, folder, extended=extended))
    counts = (len(MAIN + SENSITIVITY) * 2 + len(MAIN)) if extended else 3 * len(SIX)
    assert len(data) == len(GROUPS["Dev-6"]) * counts
    dest = PUBLIC / (name + ".csv")
    if folder:
        dest.write_text(table(data))
    assert table(data) == dest.read_text()
    overview(data)


if __name__ == "__main__":
    main(sys.argv[1:])
