"""Unscored, fixed-budget comparisons of data-free synthesized routing rules."""

from __future__ import annotations

from collections import Counter, defaultdict

from scripts.s3 import agile_designs as d

s = d.STATIC
length = len(d.FEATURES)
MODES = ("structural", "mixed")
BUILTIN = (
    "allocate",
    "semantic",
    "fixed",
    "shuffled",
    "consensus_static",
    "consensus",
    "remove_votes",
)
NAMES = (*BUILTIN, *(role + "_" + v for role in sorted(d.ROLES) for v in MODES))
BUDGETS = (1, 2, 3, 4)


def median(a):
    if not a:
        return 0
    a = sorted(a)
    return a[len(a) // 2] + a[(len(a) - 1) // 2]


def electorate(uid, designs):
    assert set(designs) == {(u, r) for u in d.m.bank.UIDS for r in d.ROLES}
    chosen = {k: v for k, v in designs.items() if k[0] != uid and v is not None}

    def combine(mode, role=None):
        width = s if mode == MODES[0] else length
        vectors = [v[mode] for (_, r), v in chosen.items() if role is None or r == role]
        assert all(len(v) == width for v in vectors)
        return tuple(median([z[i] for z in vectors]) for i in range(width))

    z = combine("mixed")
    return dict(
        consensus_static=combine("structural"),
        consensus=z,
        remove_votes=z[:s],
        **{role + "_" + mode: combine(mode, role) for role in sorted(d.ROLES) for mode in MODES},
    )


def extras(votes, group, index):
    answer = votes[group] or []
    for j, (num, basis) in enumerate(answer):
        if num == index:
            return [int(j == 0), int(j == 1), int(basis == "producer")]
    return [0, 0, 0]


def points(terms, x):
    assert len(terms) in (s, length) and len(x) == length
    return sum(c * a for c, a in zip(terms, x[: len(terms)], strict=True))


def ordered(pool, name, weights, votes):
    # No special treatment for candidate identity during scoring.
    def key(c):
        if name == "allocate":
            return -c["rank"], c["original"], c["tie"]
        if name == "shuffled":
            return (c["tie"],)
        if name == "semantic":
            e = extras(votes, c["group"], c["index"])
            # Prefixes first prioritize a first pick, then a second.
            return -e[0], -e[1], c["tie"]
        if name == "fixed":
            return -c["rank"], c["original"], c["tie"]
        x = c["x"]
        advice = (
            extras(votes, c["group"], c["index"]) if len(weights[name]) == length else [0, 0, 0]
        )
        return -points(weights[name], x + advice), c["tie"]

    return sorted(pool, key=key)


def distinct(entries, cap, spread):
    result = []
    spent = Counter()
    pairs = set()
    delayed = []
    if not cap:
        return result

    def insert(c):
        g = c["group"]
        if spent[g] >= 2:
            return
        result.append((g, c["index"]))
        pairs.add(c["pair"])
        spent[g] += 1

    for r in entries:
        if spread and r["pair"] in pairs:
            delayed.append(r)
        else:
            insert(r)
        if len(result) == cap:
            return result
    for r in delayed:
        insert(r)
        if len(result) == cap:
            return result
    raise ValueError("Unfillable budget")


def schedule(profiles, votes, designs):
    by = defaultdict(list)
    seen = set()
    for c in profiles:
        g = c["group"]
        assert (g, c["index"]) not in seen and g in votes
        seen.add((g, c["index"]))
        by[c["uid"]].append(c)
    assert set(g for g, _ in seen) == set(votes) and set(by) == set(d.m.bank.UIDS)
    for g, a in votes.items():
        a = a or []
        assert len(a) <= 2 and len({i for i, b in a}) == len(a)
        assert all(type(i) is int and (g, i) in seen and b in ("producer", "usage") for i, b in a)
    for uid in d.m.bank.UIDS:
        pool = by[uid]
        groups = {r["group"] for r in pool}
        total = sum(len(votes[g] or ()) for g in groups)
        weights = electorate(uid, designs)
        for name in NAMES:
            ranking = ordered(pool, name, weights, votes)
            route = distinct(ranking, total, spread=name not in ("allocate", "semantic"))
            if name == "semantic":
                assert set(route) == {(g, i) for g in groups for i, b in (votes[g] or ())}
            for part in BUDGETS:
                take = route[: (total * part + 3) // 4]
                yield uid, name, part, take
