"""Match nominated requests across the two studies without pooling solver visits."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import sys

from scripts.s3.report_primary import index, load
from scripts.v31.s3_tables import emit, MODES, UIDS

FIELDS = ("uid", "mode", "request", "physical", "observed", "matched", "previous")
SUBJECTS = ("nominated", "witnessed_nominated", "matched", "visited", "verified", "matched_visited",
            "matched_verified", "matched_published")


def location(row):
    votes = Counter()
    sites = set()
    for state, where, n in json.loads(row["reasons"]):
        assert state in ("refused", "verified") and n > 0
        sites.add(where)
        votes[state] += n
    assert sum(votes.values()) == int(row["visits"]) and votes["verified"] == int(row["verified"])
    want = "verified" if votes["verified"] else ("refused" if votes["refused"] else "unvisited")
    assert want == row["result"]
    return ",".join(sorted(sites))


def tally(row):
    visited, proven = row["result"] != "unvisited", row["result"] == "verified"
    witness, match, live = (int(row[k]) for k in ("observed", "matched", "matched_live"))
    assert 0 <= live <= match <= witness <= 1
    return Counter(nominated=1, witnessed_nominated=witness, matched=match, visited=int(visited),
                   verified=int(proven), matched_visited=match * visited, matched_verified=match * proven,
                   matched_published=live)


def audited(rows, reports):
    tally_by = defaultdict(Counter)
    count = 0
    for row in rows:
        assert int(row["uid"]) in UIDS and row["mode"] in MODES
        tally_by[row["uid"], row["mode"]].update(tally(row))
        count += 1
    assert len(reports) == len(UIDS) * len(MODES)
    for key, item in reports.items():
        assert all(tally_by[key][k] == int(item[k]) for k in SUBJECTS)
    out = index(rows, "uid", "mode", "request")
    assert len(out) == count
    return out


def changes(a, b):
    assert all(a[k] == b[k] for k in FIELDS)
    report = {k: b[k] for k in FIELDS}
    for stage, row in (("a", a), ("b", b)):
        report[stage + "_reasons"] = location(row)
        for k in ("first", "last", "changed", "result", "visits", "verified", "matched_live"):
            report[stage + "_" + k] = row[k]
        states = json.loads(row["states"])
        assert states[0] == row["first"] and states[-1] == row["last"]
        assert int(row["changed"]) == int(len(set(states)) > 1)
        report[stage + "_ever_mixed"] = int("mixed" in states)
        report[stage + "_ever_clean"] = int("clean_only" in states)
    status = lambda x: "matched" if int(x["matched"]) else ("unmatched" if int(x["observed"]) else "unobserved")
    return dict(report, class_of_observation=status(b), layer_changed=int(a["result"] != b["result"]),
                visited_delta=int(b["result"] != "unvisited") - int(a["result"] != "unvisited"),
                verified_delta=int(b["result"] == "verified") - int(a["result"] == "verified"),
                live_delta=int(b["matched_live"]) - int(a["matched_live"]))


def grouped(rows, keys):
    data = defaultdict(Counter)
    for r in rows:
        label = tuple(r[k] for k in keys)
        data[label].update(requests=1, visits_a=int(r["a_visits"]), visits_b=int(r["b_visits"]),
                           changed_layer=r["layer_changed"], changed_host=int(r["a_last"] != r["b_last"]),
                           verified_a=int(r["a_result"] == "verified"), verified_b=int(r["b_result"] == "verified"),
                           live_a=int(r["a_matched_live"]), live_b=int(r["b_matched_live"]))
    assert sum(rec["requests"] for rec in data.values()) == len(rows)
    for key, val in sorted(data.items()):
        yield dict(zip(keys, key, strict=True), **val)


def release(build):
    old, new = [audited(load(tag + "_hosts"), index(load(tag + "_nomination_checks"), "uid", "mode"))
                for tag in ("s6a", "s6b")]
    assert old.keys() == new.keys()
    rows = [changes(old[key], new[key]) for key in sorted(old)]
    emit("s6b_request_changes", rows, build)
    base = ("uid", "mode", "class_of_observation")
    emit("s6b_host_changes", grouped(rows, (*base, "a_last", "b_last", "a_result", "b_result")), build)
    emit("s6b_reason_changes", grouped(rows, (*base, "a_reasons", "b_reasons")), build)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build or no arguments")
    release(bool(sys.argv[1:]))
