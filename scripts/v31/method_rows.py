"""Check whether equal exact counts hide a different closed support or an open boundary."""

from __future__ import annotations

import json
import sys
from collections import Counter
from itertools import product

from scripts.v31.check_public import load
from scripts.v31.method_effect import ARMS
from scripts.v31.native import DEV, NAMES, is_test, write
from scripts.v31.native_report import PUB, fingerprint, load as read
from scripts.v31.receiver_report import RULES
from scripts.v31.replay_receiver import receipts

BASIS = "S2.plain"
PATH = PUB / "method_closed_rows.json"


def closed(rows):
    return Counter(fingerprint(t) for t in rows if t[3] and not t[-1])


def difference(before, after):
    first, last = closed(before), closed(after)
    keys = set(first - last) | set(last - first)
    sites = {tuple(x[:3]) for data in (before, after) for x in data if fingerprint(x) in keys}
    return [
        dict(
            site=list(key),
            old=[x for x in before if tuple(x[:3]) == key],
            new=[x for x in after if tuple(x[:3]) == key],
        )
        for key in sorted(sites)
    ]


def project(uid):
    data = {a + "." + b: read("method_" + b + "_0", a, uid) for a, b in product(ARMS, RULES)}
    base = data[BASIS]["types"]
    common = set.intersection(*(set(closed(r["types"])) for r in data.values()))
    results = {}
    for k, r in data.items():
        tags = sorted(t for t in r["edges"] if t[3] == "Exact")
        results[k] = dict(
            archive=receipts(r),
            exact_rows=len(tags),
            exact_digest=fingerprint(tags),
            closed_digest=fingerprint(closed(r["types"])),
            changed=difference(base, r["types"]),
        )
    return dict(shared_closed_distinct=len(common), states=results)


def changes(details, view):
    gain = loss = 0
    assert len({tuple(x["site"]) for x in details}) == len(details)
    for item in details:
        site = item["site"]
        assert len(site) == 3
        assert all(t[:3] == site for t in item["old"] + item["new"])
        a, b = closed(item["old"]), closed(item["new"])
        assert a != b
        if view == "All" or not is_test(site[0]):
            gain += (b - a).total()
            loss += (a - b).total()
    return gain, loss


def verify(uid, item, archive, totals):
    states = item["states"]
    assert set(states) == {a + "." + b for a, b in product(ARMS, RULES)}
    assert len({(r["exact_rows"], r["exact_digest"]) for r in states.values()}) == 1
    assert all(len(bytes.fromhex(r["exact_digest"])) == 32 for r in states.values())
    for k, r in states.items():
        assert r["archive"] == archive[f"{uid}.{k}"]
        assert len(bytes.fromhex(r["closed_digest"])) == 32
        assert (states[BASIS]["closed_digest"] == r["closed_digest"]) == (not r["changed"])
        for view in ("Production", "All"):
            new = totals[NAMES[uid], k, view]
            old = totals[NAMES[uid], BASIS, view]
            gain, loss = changes(r["changed"], view)
            assert new - old == gain - loss
            if view == "All":
                assert new >= item["shared_closed_distinct"]
        if r["changed"]:
            print(NAMES[uid], k, "changed coordinates", len(r["changed"]))


def run(record=False):
    if record:
        data = {str(uid): project(uid) for uid in DEV}
        write(PATH, data)
    data = json.loads(PATH.read_text())
    archive = json.loads((PUB / "method_replay.json").read_text())
    values = {
        (r["project"], r["arm"] + "." + r["receiver"], r["view"]): int(r["closed_typed"])
        for r in load("method_global.csv")
    }
    assert set(data) == set(map(str, DEV))
    for uid in DEV:
        verify(uid, data[str(uid)], archive, values)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Enable assertions, optional record")
    run(bool(sys.argv[1:]))
