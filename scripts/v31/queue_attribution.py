"""Decompose observed pair changes by publication stage and query eligibility.

All statement coordinates refer to masked source. Only the scheduler runs at the
larger menu sizes. No accuracy gains can be inferred from these opportunities.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict

from scripts.v31.matched import LIMIT, design
from scripts.v31.native import canonical, pairs, truth_for
from scripts.v31.native_report import exact, fingerprint, load, valid
from scripts.v31.queue_stage import BUDGETS, DIRECTORY


def layers(uid, arm):
    global_row = json.loads((DIRECTORY / arm / f"{uid}.json").read_text())
    local = load("blinded", arm, uid)
    assert global_row["uid"] == uid and global_row["arm"] == arm
    assert global_row["design"] == local["design"] == fingerprint(design())
    assert global_row["accepted"] == local["accepted"]
    assert len(global_row["menu"][str(LIMIT)]) == local["local_budget"]["scheduled"]
    assert local["local_budget"]["deferred"] == 0
    return global_row, local


def calls_at(global_only):
    by_host = defaultdict(set)
    for host, stmt, line in global_only["calls"]:
        by_host[host, line].add(stmt)
    return by_host


def lines(local, pair):
    return sorted(
        {line for a, b, line, *_ in local["edges"] if (canonical(a), canonical(b)) == pair}
    )


def menu_at(global_only, host, at, size):
    reached = set()
    for parent, stmt, _, kind, _ in global_only["menu"][str(size)]:
        if host == parent and stmt in at and kind == "CallCallee":
            reached.add(stmt)
    return sorted(reached)


def status(pair, at, layers):
    glob, final = layers
    rows = {(canonical(a), canonical(b)): set() for a, _, _, _, b, ok, *p in glob["accepted"] if ok}
    for a, line, stmt, _, b, ok, *p in glob["accepted"]:
        if ok:
            rows[canonical(a), canonical(b)].add(
                (stmt, line, "source" if p == ["source"] else "fallback")
            )
    target = rows.get(pair, set())
    menu = {str(n): menu_at(glob, pair[0], at, n) for n in BUDGETS}
    return dict(
        global_raw=pair in pairs(glob["raw"]),
        global_export=pair in pairs(glob["edges"]),
        final_raw=pair in pairs(final["raw"]),
        final_export=pair in pairs(final["edges"]),
        exact=pair in exact(final, "All"),
        local_selected=menu[str(LIMIT)] != [],
        sources=sorted(s for s, l, p in target if p == "source"),
        fallback=sorted(s for s, l, p in target if p == "fallback"),
        menu=menu,
    )


def contrast(before, after, obs):
    assert before[0]["calls"] == after[0]["calls"]
    by_pos = calls_at(before[0])
    left, right = (pairs(x[1]["edges"]) & obs for x in (before, after))
    changed = []
    for pair in sorted(left ^ right):
        active = before if pair in left else after
        locations = lines(active[1], pair)
        at = {s for line in locations for s in by_pos[pair[0], line]}
        changed.append(
            dict(
                caller=pair[0],
                target=pair[1],
                production=valid("Production", pair),
                direction="lost" if pair in left else "gained",
                lines=locations,
                statements=sorted(at),
                reference=status(pair, at, before),
                counterpart=status(pair, at, after),
            )
        )
    return changed


def classify(row):
    a, b = row["reference"], row["counterpart"]
    if row["direction"] == "gained":
        a, b = b, a
    if a["global_export"] and not b["global_export"]:
        return "global_only_in_winner"
    if a["global_export"] and b["global_export"]:
        return "global_both"
    if b["global_export"]:
        return "global_only_in_other"
    if a["local_selected"] and not b["local_selected"]:
        return "local_menu_differs"
    if a["local_selected"] and b["local_selected"]:
        return "local_both"
    return "no_direct_winner_menu"


def menu_set(stage, n):
    return {tuple(row) for row in stage["menu"][str(n)]}


def report(uid, alternative="AO2"):
    a = layers(uid, "H")
    b = layers(uid, alternative)
    obs, _ = truth_for(uid)
    for budget in BUDGETS:
        x, y = menu_set(a[0], budget), menu_set(b[0], budget)
        print("menu", budget, len(x), len(x & y), len(y))
    rows = contrast(a, b, obs)
    for direction in ("gained", "lost"):
        subset = [r for r in rows if r["direction"] == direction]
        print(direction, len(subset), Counter(classify(r) for r in subset))
        print(Counter((r["target"], classify(r)) for r in subset).most_common(12))
    return rows


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    report(23)
