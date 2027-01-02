"""Disjoint client and native evidence states on the registered score sets.

This optional diagnostic consumes scored cells only. Public replay checks both
marginals, observed status, gross turnover and target-kind totals for each arm.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

from scripts.s3.s6d23_review import common as c, review

PLAN = "c1e84736b107fb1693805a3bbea592fdb2e947a5f59d231600c2351728346f2e"
FILE = c.BASE / "scale3_s6d23_transitions.csv"
CONTROLS = tuple(k for k in c.ARMS if k != "L")
KINDS = ("__init__", "__new__", "other_dunder", "ordinary")
STATES = {
    "joint": {"exported", "exact", "raw", "joint"},
    "different_lines": {"exported", "exact", "raw", "divergent"},
    "client_only": {"exported", "exact", "client_only"},
    "weak_with_native": {"exported", "raw", "raw_only"},
    "weak_only": {"exported"},
    "native_unexported": {"raw", "raw_only"},
    "absent": set(),
}
METRICS = tuple(k for k in c.METRICS if k not in {"linked", "dual"})
HEADER = ("mode", "uid", "control", "observed", "kind", "before", "after", "pairs")


def plan():
    p = c.load(c.BASE / "scale3_s6d23_provenance_plan.json", PLAN)
    assert (
        p["seal"] == c.SEAL and tuple(p["states"]) == tuple(STATES) and tuple(p["target"]) == KINDS
    )
    assert set.union(*STATES.values()) == set(METRICS)


def target(name):
    label = name.replace(":", ".").rsplit(".", 1)[-1]
    if label in KINDS[:2]:
        return label
    if len(label) > 4 and label.startswith("__") and label.endswith("__"):
        return "other_dunder"
    return "ordinary"


def state(bag, pair):
    if pair in bag["joint"]:
        return "joint"
    native = pair in bag["raw"]
    if pair in bag["exact"]:
        return "different_lines" if native else "client_only"
    if pair in bag["exported"]:
        return "weak_with_native" if native else "weak_only"
    return "native_unexported" if native else "absent"


def population(gold, sets):
    assert set(sets) == set(c.ARMS)
    domain = set(gold)
    for bag in sets.values():
        assert bag["joint"] <= bag["exact"] <= bag["exported"]
        assert bag["joint"] <= bag["raw"]
        domain.update(bag["raw"], bag["exported"])
    return domain


def generate(mode, uid, gold, sets):
    tally = Counter()
    for pair in population(gold, sets):
        observed = int(pair in gold)
        kind = target(pair[1])
        after = state(sets["L"], pair)
        for control in CONTROLS:
            tally[control, observed, kind, state(sets[control], pair), after] += 1
    for key, n in sorted(tally.items()):
        yield dict(zip(HEADER, (mode, uid, *key, n), strict=True))


def private(folder, tables):
    for mode, uid in product(c.MODES, c.UIDS):
        sets = {}
        gold = None
        for arm in c.ARMS:
            sig = tables["fingerprints"][mode, uid, arm]
            path = folder / mode / f"{uid}.{arm}.json"
            row = c.load(path, sig["score"])
            assert c.review_key(row) == (mode, uid, arm)
            assert (
                row["seal"] == c.SEAL
                and row["engine"] == c.ENGINE
                and row["record"] == sig["record"]
            )
            assert row["inventory"] == sig["inventory"] == c.digest(row["observed"])
            actual = set(map(tuple, row["observed"]))
            if gold is None:
                gold = actual
            assert gold == actual
            sets[arm] = {
                k: set(map(tuple, row["sets"][k])) for k in ("exported", "exact", "raw", "joint")
            }
        yield from generate(mode, uid, gold, sets)


def parse(rows):
    seen = set()
    groups = defaultdict(list)
    for row in rows:
        assert tuple(row) == HEADER
        m, u, k = row["mode"], int(row["uid"]), row["control"]
        flag, kind = int(row["observed"]), row["kind"]
        before, after = row["before"], row["after"]
        count = int(row["pairs"])
        for x, y in ((flag, "observed"), (u, "uid"), (count, "pairs")):
            assert str(x) == str(row[y])
        key = m, u, k, flag, kind, before, after
        assert key not in seen
        seen.add(key)
        assert m in c.MODES and u in c.UIDS and k in CONTROLS and flag in (0, 1)
        assert kind in KINDS and before in STATES and after in STATES and count > 0
        groups[m, u, k].append((flag, kind, before, after, count))
    return groups


def count(group):
    left, right, turn = Counter(), Counter(), Counter()
    for observed, _kind, x, y, n in group:
        if observed:
            left["labels"] += n
            right["labels"] += n
        for name in METRICS:
            past = name in STATES[x]
            now = name in STATES[y]
            if past:
                left[name] += n
                left[name + "_hits"] += n * observed
            if now:
                right[name] += n
                right[name + "_hits"] += n * observed
            if past and now:
                turn[name, "common"] += n * observed
            elif past:
                turn[name, "loss"] += n * observed
                turn[name, "less"] += n
            elif now:
                turn[name, "gain"] += n * observed
                turn[name, "more"] += n
    return left, right, turn


def reconcile(tables, key, group):
    m, u, control = key
    before, after, turn = count(group)
    for arm, values in ((control, before), ("L", after)):
        ref = tables["counts"][m, u, arm]
        assert ref["labels"] == values["labels"]
        for name in METRICS:
            for suffix in ("", "_hits"):
                field = name + suffix
                assert ref[field] == values[field], (key, arm, field)
    for name in METRICS:
        expected = tables["pairs"][m, u, "L", control, name]
        for field in ("more", "less", "gain", "loss", "common"):
            assert turn[name, field] == expected[field], (key, name, field)


def verify(tables, rows):
    plan()
    groups = parse(rows)
    assert set(groups) == set(product(c.MODES, c.UIDS, CONTROLS))
    for m, u in product(c.MODES, c.UIDS):
        shared = None
        at_least_once = Counter()
        for ctrl in CONTROLS:
            key = m, u, ctrl
            reconcile(tables, key, groups[key])
            totals = Counter()
            for seen, kind, old, new, n in groups[key]:
                totals[seen, kind, new] += n
                if old != "absent" or new != "absent":
                    at_least_once[seen, kind, new] += n
            if shared is None:
                shared = totals
            assert shared == totals, (m, u, ctrl)
        for kind in KINDS:
            assert at_least_once[0, kind, "absent"] >= shared[0, kind, "absent"]
    return groups


def results(folder, output, source=None):
    c.checked()
    _, tables, _, _ = review.results(folder)
    if source is not None:
        rows = list(private(source, tables))
        verify(tables, rows)
        c.write_once(output, c.csv_data(rows))
    rows = c.read_csv(output)
    groups = verify(tables, rows)
    print("Paired state tables", len(groups), "nonzero rows", len(rows), c.sha(output))
    return groups


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--directory", type=Path, default=review.DIRECTORY)
    p.add_argument("--output", type=Path, default=FILE)
    p.add_argument(
        "--collect", type=Path, help="Optional private directory of complete signed scores"
    )
    args = p.parse_args()
    results(args.directory, args.output, args.collect)


if __name__ == "__main__":
    main()
