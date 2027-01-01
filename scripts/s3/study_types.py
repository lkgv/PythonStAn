"""Coordinate-level accounting for the shared cells of the two repairs.

Encode each observed site's predicted set by one integer. Zero denotes absence,
positive denotes closed and negative denotes open. Per-group dictionaries of
type digests suffice to test set equality and strict inclusion across runs.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import sys

from scripts.s3 import risks, study_membership, study_pairs, study_results
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native_report import PUB
from scripts.v31.s3_extract import identities
from scripts.v31.s3_results import compact
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import MODES, UIDS, emit, read, receipt
from scripts.v31.s3_type_scores import reference, type_rows

TAGS = ("s2r", "s6a", "s6b")


def armset(tag, uid, mode):
    path = receipt(uid, mode) if tag == "s2r" else study_results.path(tag, uid, mode)
    records = {r["label"]: r for r in read(path)["arms"] if r["k"] == 200}
    return {arm: records[arm] for arm, k in study_pairs.expected("s6a", uid, mode)}


def encode(item, tokens, groups):
    names = tuple(sorted(tokens.setdefault(t, len(tokens)) for t in item["predicted"]))
    if not names:
        assert item["state"] == "absent"
        return 0
    assert item["state"] in ("closed", "open") and len(names) == len(set(names))
    value = groups.setdefault(names, len(groups))
    return value if item["state"] == "closed" else -value


def pack(records, observed, shape, raw, earlier=None):
    tokens, groups = {}, {(): 0}
    numbers = identities(observed["types"])
    order = digest(sorted(numbers))
    outputs, keys, prod = {}, {}, None
    tracked = set()
    for source in earlier or ():
        assert source["order"] == order
        tracked.update(source["issues"].values())
    for arm, row in records.items():
        item = raw(arm)
        assert digest(item) == row["receipt"] and row["coordinate_order"] == order
        data = type_rows(item, shape, observed)
        assert len(data) == len(numbers)
        vals = [None] * len(data)
        for r in data:
            i = numbers[tuple(r["site"])]
            assert vals[i] is None
            vals[i] = encode(r, tokens, groups)
        production = sorted(numbers[tuple(r["site"])] for r in data if r["production"])
        assert prod is None or production == prod
        prod = production
        for view, info in row["views"].items():
            keep = [r for r in data if view == "All" or r["production"]]
            assert digest(keep) == info["audit"]
            for issue in info["flags"] + info["resolved"]:
                key = tuple(issue["site"])
                keys[digest(key)] = numbers[key]
        outputs[arm] = dict(receipt=row["receipt"], states=vals)
        if earlier:
            outputs[arm].update(study_membership.snapshot(data, numbers, tracked))
    return dict(order=order, production=prod, issues=keys, tokens=[digest(t) for t in tokens],
                groups=list(map(list, groups)), outputs=outputs)


def prepare(base, tag, uid, mode, folder):
    def raw(label, build=mode):
        return read(filename(base, tag, build, uid, label, 200))

    records = armset(tag, uid, mode)
    full = raw("B", "full")["projection"]["shape"]
    shape = full if mode == "full" else raw("B")["projection"]["shape"]
    obs = reference(base, uid, mode, full["mro"], folder)
    earlier = [read(path(prev, uid, mode)) for prev in TAGS[:TAGS.index(tag)]]
    return pack(records, obs, shape, raw, earlier)


def pool(data):
    tokens = data["tokens"]
    assert len(tokens) == len(set(tokens)) and all(len(t) == 64 for t in tokens)
    groups = data["groups"]
    assert groups[0] == [] and len(groups) == len({tuple(v) for v in groups})
    assert all(ids == sorted(set(ids)) and (not ids or 0 <= min(ids) <= max(ids) < len(tokens))
               for ids in groups)
    return [frozenset(tokens[i] for i in ids) for ids in groups]


def decode(data, row, view, sets):
    obj = data["outputs"][row["label"]]
    assert obj["receipt"] == row["receipt"] and row["coordinate_order"] == data["order"]
    codes = obj["states"]
    index = range(len(codes)) if view == "All" else data["production"]
    result = {i: codes[i] for i in index}
    assert len(result) == row["views"][view]["values"]["sites"]
    assert all(type(n) is int and abs(n) < len(sets) for n in result.values())
    assert sorted(i for i, n in result.items() if n > 0) == row["views"][view]["closed"]
    return result


def state(code):
    if code == 0:
        return "absent"
    return "closed" if code > 0 else "open"


def relation(old, new):
    if old == new:
        return "equal"
    if old < new:
        return "widened"
    if old > new:
        return "narrowed"
    return "replaced"


def accounting(before, after, a, b):
    assert before.keys() == after.keys()
    states = ("absent", "open", "closed")
    transitions, progress = Counter(), Counter()
    for i, x in before.items():
        y = after[i]
        transitions[state(x), state(y)] += 1
        if min(x, y) > 0:
            progress[relation(a[x], b[y])] += 1
    report = {f"{x}_to_{y}": transitions[x, y] for x in states for y in states}
    assert sum(report.values()) == len(before)
    assert sum(progress.values()) == report["closed_to_closed"]
    report.update({"kept_" + k: progress[k] for k in ("equal", "widened", "narrowed", "replaced")})
    for name, codes, pool in (("before", before, a), ("after", after, b)):
        widths = [len(pool[n]) for n in codes.values() if n > 0]
        kept = [len(pool[n]) for i, n in codes.items() if before[i] > 0 and after[i] > 0]
        report.update({name + "_closed": len(widths), name + "_single": widths.count(1),
                       name + "_members": sum(widths), name + "_kept_members": sum(kept)})
    return report


def issues(data, old, new, before, after, a, b, view):
    l, r = old["views"][view], new["views"][view]
    flaws = [risks.defects(v)["type"] for v in (l, r)]
    external = {tuple(e["site"]) for e in r["resolved"]}
    for key in sorted(set.union(*flaws)):
        i = data[digest(key)]
        x, y = before[i], after[i]
        left, right = a[abs(x)], b[abs(y)]
        status = "added" if key not in flaws[0] else "persistent"
        if key not in flaws[1]:
            status = "external" if key in external else ("covered" if y > 0 else state(y))
        assert (x > 0 or key not in flaws[0]) and (y > 0 or key not in flaws[1])
        yield dict(coordinate=compact(key), ordinal=i, status=status,
                   before=state(x), after=state(y), relation=relation(left, right),
                   width_before=len(left), width_after=len(right))


def compare(source, tag, uid, mode, first, last):
    assert first["order"] == last["order"] and first["production"] == last["production"]
    index = dict(first["issues"], **last["issues"])
    assert all(index[k] == v for k, v in first["issues"].items())
    a, b = pool(first), pool(last)
    ref, target = armset(source, uid, mode), armset(tag, uid, mode)
    assert ref.keys() == target.keys() == first["outputs"].keys() == last["outputs"].keys()
    for arm, new in target.items():
        old = ref[arm]
        study_results.matched(old, new)
        for view in sorted(new["views"]):
            before = decode(first, old, view, a)
            after = decode(last, new, view, b)
            ident = dict(source=source, study=tag, uid=uid, mode=mode, arm=arm, view=view)
            details = list(issues(index, old, new, before, after, a, b, view))
            missed = study_membership.verify(last, new, view, after, b)
            errors = {index[digest(k)] for k in risks.defects(old["views"][view])["type"]}
            external = {index[digest(r["site"])] for r in old["views"][view]["resolved"]}
            impact = study_membership.costs(before, after, a, b, missed, errors, external)
            evidence = study_membership.detail(details, old, new, last, view)
            yield dict(ident, **accounting(before, after, a, b), **impact), [dict(ident, **i) for i in evidence]


def path(tag, uid, mode):
    assert tag in TAGS and uid in UIDS and mode in MODES
    return PUB / f"scale3_{tag}_type_sets_{mode}_{uid}.json"


def release(tag, base=None, folder=None, projects=UIDS):
    assert tag in TAGS
    matrix, ledger = [], []
    for uid in projects:
        for mode in MODES:
            destination = path(tag, uid, mode)
            if base:
                use(destination, prepare(base, tag, uid, mode, folder))
            data = read(destination)
            sets = pool(data)
            for row in armset(tag, uid, mode).values():
                for view in row["views"]:
                    decode(data, row, view, sets)
            for earlier in TAGS[:TAGS.index(tag)]:
                first = read(path(earlier, uid, mode))
                for report, cases in compare(earlier, tag, uid, mode, first, data):
                    matrix.append(report)
                    ledger.extend(cases)
            print(tag, mode, uid, "states", len(data["outputs"]), digest(data), flush=True)
    if tag != "s2r" and projects == UIDS:
        assert len(matrix) == 99 * TAGS.index(tag)
        emit(tag + "_width", matrix, bool(base))
        emit(tag + "_type_incidents", ledger, bool(base))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or not args:
        raise SystemExit("Use [--build STAGING TYPE_FOLDER] TAG")
    if len(args) == 1:
        release(args[0])
    else:
        assert len(args) == 4 and args[0] == "--build"
        release(args[3], Path(args[1]), Path(args[2]))
