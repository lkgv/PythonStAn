"""Show retention of the original closures and the verifier's matched requests."""
from __future__ import annotations

import sys

from scripts.s3 import figures as art
from scripts.s3.figures import BRAND, FAINT, GREEN, GRID, INK, PROJECTS, RED, line, text
from scripts.s3.report_primary import index, load
from scripts.s3.report_projection import sum_width

AMBER = "#d28824"


def bar(start, y, width, values, colors):
    assert all(n >= 0 for n in values) and width > 0 and sum(values) > 0
    parts = []
    x = start
    for v, color in zip(values, colors, strict=True):
        right = x + width * v / sum(values)
        if v:
            parts.append(line(x, y, right, y, color, 15))
        x = right
    assert abs(start + width - x) < 1e-8
    return parts


def legend(x, y, label, color):
    return [line(x, y-5, x+18, y-5, color, 12), text(x+26, y, label, 15, FAINT)]


def retention(tag):
    rows = index(load(tag + "_width"), "uid", source="s2r", mode="full", arm="L", view="Production")
    counts = index(load(tag + "_views"), "uid", mode="full", arm="L", k=200, view="Production")
    study = "projection" if tag == "s6a" else "cumulative"
    desc = f"Full build, production files, guided L at K = 200. The {study} repair is compared with the registered S2R result."
    elements = [text(36, 108, desc, 17, FAINT)]
    elements.extend(legend(36, 145, "Same set and still closed", GREEN))
    elements.extend(legend(300, 145, "Changed set and still closed", BRAND))
    elements.extend(legend(590, 145, "Reopened or absent", AMBER))
    elements.append(line(36, 166, 1224, 166))
    columns = ((758, "Kept %"), (847, "Prior"), (929, "Kept"), (1016, "Lost"), (1100, "New"), (1222, "Flags"))
    elements.extend(text(x, 193, label, 15, FAINT, "end", True) for x, label in columns)
    elements.extend((text(36, 193, "Project", 15, FAINT, bold=True),
                     text(205, 193, "All prior closed coordinates = 100%", 15, FAINT, bold=True)))
    for i, (key, name) in enumerate((*PROJECTS, ("all", "All nine"))):
        pooled = key == "all"
        keys = list(rows) if pooled else [(key,)]
        w = sum_width([rows[k] for k in keys])
        errors = sum(int(counts[k]["residual"]) for k in keys)
        prior, closed = w["before_closed"], w["closed_to_closed"]
        assert prior > 0
        same = w["kept_equal"]
        y = 224 + i * 41 + (10 if i >= 3 else 0) + (12 if pooled else 0)
        if i in (3, 9):
            elements.append(line(36, y-26, 1224, y-26))
        elements.append(text(36, y+5, name, 17, INK, bold=pooled or i < 3))
        elements.extend(bar(205, y, 452, [same, closed-same, prior-closed], [GREEN, BRAND, AMBER]))
        values = (f"{closed*100/prior:.1f}%", f"{prior:,}", f"{closed:,}", f"{prior-closed:,}",
                  f"{w['after_closed']-closed:,}", f"{w['prior_errors']} → {errors}")
        for (x, _), value in zip(columns, values, strict=True):
            color = RED if x == 1222 and errors else INK
            elements.append(text(x, y+5, value, 16, color, "end", pooled))
    elements.extend((line(36, 641, 1224, 641),
                     text(36, 671, "Flags count observed closed-type exclusions before and after the repair. New closures fall outside the original denominator.",
                          15, FAINT)))
    return art.canvas("How much of the original type coverage survived?", desc, 694, elements)


def verification():
    desc = "Only requests with an observed expression and a matching nominee enter these bars. Each project uses its own denominator."
    parts = [text(36, 110, desc, 16, FAINT)]
    for x, title, color in ((36, "No visit", GRID), (211, "Refused", AMBER),
                            (380, "Verified without matching export", BRAND), (740, "Matching export", GREEN)):
        parts.extend(legend(x, 148, title, color))
    parts.append(line(36, 168, 1224, 168))
    labels = ((842, "Matched"), (968, "Visited"), (1094, "Verified"), (1224, "Published"))
    parts.extend(text(x, 197, name, 15, FAINT, "end", True) for x, name in labels)
    parts.append(text(36, 197, "Full build", 15, FAINT, bold=True))
    series = [(s, index(load(prefix + "nomination_checks"), "uid", mode="full"))
              for s, prefix in (("S2R", ""), ("Study A", "s6a_"), ("Study B", "s6b_"))]
    for i, (key, name) in enumerate(PROJECTS[:3]):
        rows = [r[key,] for _, r in series]
        assert len({r["matched"] for r in rows}) == 1
        y = 223 + i*138
        parts.append(text(36, y+45, name, 17, bold=True))
        for j, ((label, _), row) in enumerate(zip(series, rows, strict=True)):
            n = int(row["matched"])
            visit, accepted, live = (int(row[k]) for k in ("matched_visited", "matched_verified", "matched_published"))
            elsewhere = int(row["matched_publication_without_visit"])
            # Assign any overlapping independent publication to the last bucket.
            absent = int(row["matched_no_direct"]) + int(row["matched_not_visited"])
            refused = int(row["matched_refused"])
            assert n == absent + refused + accepted and n == absent + visit
            # An independent publication may lack a directed visit. The raw CSV retains this distinction.
            if elsewhere:
                ident = dict(uid=key, mode="full", matched="1", matched_live="1")
                from scripts.s3.report_primary import subset
                assert label != "S2R"
                history = load("s6a_hosts" if label == "Study A" else "s6b_hosts")
                subset_rows = list(subset(history, **ident))
                seen, rejected = (sum(r["result"] == outcome for r in subset_rows)
                                  for outcome in ("unvisited", "refused"))
                assert seen + rejected == elsewhere
                absent -= seen
                refused -= rejected
            values = (absent, refused, int(row["matched_verified_without_publication"]), live)
            assert sum(values) == n
            ypos = y+j*40
            parts.append(text(177, ypos+5, label, 15, FAINT))
            parts.extend(bar(264, ypos, 463, values, (GRID, AMBER, BRAND, GREEN)))
            for (x, _), q in zip(labels, (n, visit, accepted, live), strict=True):
                parts.append(text(x, ypos+5, q, 17, GREEN if q and x == 1224 else INK, "end", j == 2))
        parts.append(line(36, y+109, 1224, y+109))
    parts.extend((text(36, 659, "Each request counts once, even if the solver revisits its statement. Published means the observed nominee has live proof support.",
                       15, FAINT),
                  text(36, 687, "A supported pair can already exist in the comparison graph. The owned-gains table checks incremental recovery separately.",
                       15, FAINT)))
    return art.canvas("How far did matching two-hop nominations get?", desc, 714, parts)


def render(tag, build):
    if tag == "s6a":
        art.publish(tag + "_coverage", retention(tag), build)
    else:
        art.publish(tag + "_verification", verification(), build)
        rows = {(r["arm"], int(r["k"])): r for r in art.read("s6b_pooled_schedule")}
        assert len(rows) == 18
        art.publish(tag + "_sweep", art.curves(rows), build)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or not args or args[0] not in ("s6a", "s6b") or args[1:] not in ([], ["--build"]):
        raise SystemExit("Use STUDY [--build]")
    render(args[0], len(args) == 2)
