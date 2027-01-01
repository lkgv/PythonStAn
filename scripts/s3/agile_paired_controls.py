"""Frozen structural and semantic selectors for an unscored paired catalog.
Feature order and tie-breaking do not depend on outcomes.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from scripts.s3 import agile_library_cards as cards
from scripts.s3.agile_catalog import key

LEVELS = (25, 50, 100, 200, 400, 800)
LOCAL = ("forward", "reverse", "pooled", "context", "cheap", "first", "last", "hash")
GLOBAL = ("context", "cheap", "hash", "open", "diverse", "single", "paired", "fusion", "ablation")
GRADE = {"direct": 4, "flow": 3, "use": 2, "weak": 1, "other": 0}
assert set(GRADE) == set(cards.BASIS)


def cast(vote, n, reverse):
    if vote is None:
        return None
    a, b, why = vote
    if (
        type(a) is not int
        or not 0 <= a < n
        or (
            b is not None
            and (type(b) is not int or not 0 <= b < n or a == b or why in ("weak", "other"))
        )
        or why not in GRADE
    ):
        raise ValueError("Invalid nomination")

    def relocate(i):
        return n - 1 - i if reverse else i

    return relocate(a), None if b is None else relocate(b), why


def boost(i, votes):
    count = weight = confident = seconds = 0
    for v in votes:
        if v is None:
            continue
        a, b, why = v
        if i == a:
            count += 1
            weight += GRADE[why]
            confident += int(GRADE[why] >= 2)
        if i == b:
            seconds += 1
    return (confident, weight, seconds, count)


def tie(g, o):
    return key("choice-rank", g, o["choice"])


def top(g, opts, votes):
    assert len(votes) == 2 and 2 <= len(opts) <= 32

    def rank(i, field):
        c = opts[i]
        tail = tie(g, c)
        if field == "hash":
            return (tail,)
        if field == "pooled":
            return (*boost(i, votes), *c["context"], tail)
        return (*c[field], tail)

    result = {
        k: max(range(len(opts)), key=lambda i: rank(i, k))
        for k in ("context", "cheap", "pooled", "hash")
    }
    result.update(first=0, last=len(opts) - 1)
    for name, v in zip(("forward", "reverse"), votes, strict=True):
        result[name] = v[0] if v is not None else None
    return result


def items(rows, votes):
    pool = defaultdict(list)
    for g, row in rows.items():
        options = row["choices"]
        if len(options) == 1:
            continue
        a, b = votes[g]
        for i, o in enumerate(options):
            data = dict(
                group=g,
                index=i,
                site=row["site"],
                choice=o["choice"],
                endpoint=o["endpoint"],
                member=row["member"],
                context=tuple(o["context"]),
                cheap=tuple(o["cheap"]),
                basis=o["basis"],
                tie=tie(g, o),
                single=boost(i, [a]),
                paired=boost(i, [a, b]),
            )
            pool[row["site"]].append(data)
    for one in pool.values():
        one.sort(key=lambda t: (t["context"], t["tie"]), reverse=True)
        best = one[0]["basis"]
        task = 0 if best in ("lexical", "import") else (1 if best == "none" else 2)
        for j, record in enumerate(one):
            record.update(band=task, depth=j, width=len(one))
            yield record


def priority(t, arm):
    static = (t["context"], t["tie"])
    if arm == "context":
        return static
    if arm == "cheap":
        return t["cheap"], t["tie"]
    if arm == "hash":
        return (t["tie"],)
    rank = (t["band"], -t["depth"], t["context"], -t["width"], t["tie"])
    if arm in ("open", "diverse"):
        return rank
    if arm in ("single", "paired"):
        return t[arm], rank
    if arm in ("fusion", "ablation"):
        confident, weight, second, count = t["paired"] if arm == "fusion" else (0, 0, 0, 0)
        # Prefer unresolved uses with real contextual support over lexical closures.
        # Promote missing-name cases only if an adviser finds a concrete route.
        novelty = int(t["band"] > 0)
        proof = 2 * confident + weight + min(1, second) + min(3, t["context"][0])
        return novelty, proof, count, rank
    raise ValueError("Unknown policy")


def queue(records, arm):
    ordered = sorted(records, key=lambda t: priority(t, arm), reverse=True)
    if arm == "diverse":
        counter = Counter()
        bearing = {}
        for i, r in enumerate(ordered):
            k = r["band"], r["member"]
            bearing[r["choice"]] = (-r["band"], counter[k], i)
            counter[k] += 1
        ordered.sort(key=lambda t: bearing[t["choice"]])
    seen = set()
    width = Counter()
    keep = []
    for r in ordered:
        if r["endpoint"] in seen or width[r["site"]] >= 2:
            continue
        seen.add(r["endpoint"])
        width[r["site"]] += 1
        keep.append([r["group"], r["index"]])
        if len(keep) == max(LEVELS):
            break
    return keep


def routes(rows, votes):
    expected = {k for k, r in rows.items() if len(r["choices"]) > 1}
    assert set(votes) == expected
    by = {g: top(g, rows[g]["choices"], votes[g]) for g in sorted(expected)}
    global_routes = {}
    for u in cards.c.NINE:
        panel = {k: v for k, v in rows.items() if v["uid"] == u}
        candidates = list(items(panel, votes))
        plans = {key: queue(candidates, key) for key in GLOBAL}
        cap = min(map(len, plans.values()))
        global_routes[str(u)] = {k: v[:cap] for k, v in plans.items()}
    return dict(local=by, panels=global_routes)
