"""Independent standard-library arithmetic checks on redacted tables alone."""

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict

EXPECTED = {
    6: ("library", 36, 50),
    15: ("full", 14, 14),
    17: ("full", 13, 15),
    23: ("full", 14, 74),
    28: ("full", 13, 13),
    39: ("full", 170, 189),
    40: ("library", 301, 369),
    41: ("full", 5, 5),
    46: ("full", 33, 34),
}
TABLES = ("events", "pairs", "counts", "status", "receipts", "commitments")
STRINGS = {"mode", "pair_sha256", "event_sha256", "matches_sha256", "status", "host_status"}


def check(condition):
    if not condition:
        raise ValueError("Invalid digest, dimensions, or arithmetic")


def digest(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def checked(root, name, expected):
    path = root / name
    check(path.is_file() and not path.is_symlink())
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == expected)
    return data


def load(root, expected):
    check(not root.is_symlink() and not root.parent.is_symlink())
    manifest = json.loads(checked(root, "manifest.json", expected))
    check(re.fullmatch(r"[0-9a-f]{64}", manifest["registry_sha256"]))
    pins = manifest["tables"]
    check(set(pins) == {key + ".csv" for key in TABLES})
    tables = {}
    for key in TABLES:
        filename = key + ".csv"
        raw = checked(root, filename, pins[filename])
        tables[key] = list(csv.DictReader(io.StringIO(raw.decode())))
    return tables


def _events(events, flags):
    groups = defaultdict(list)
    for row in events:
        check(row["mode"] == EXPECTED[row["uid"]][0])
        check(all(row[key] in (0, 1) for key in flags))
        group = groups[row["uid"], row["pair_index"]]
        check(row["ordinal"] == len(group))
        group.append(row)
        check(row["joint_witness"] == row["site_joint"] * row["exact_witness"])
        check(row["site_joint"] == row["line_joint"] * row["raw_exact_site"])
        check(
            row["line_joint"]
            == row["pair_joint"] * row["client_exact_line"] * row["raw_exact_line"]
        )
        check(row["rooted_instance_prod"] <= row["rooted_instance"] <= row["instance_receipt"])
        check(row["instance_receipt"] <= row["instance_token"] <= row["joint_witness"])
        check(row["class_call_receipt"] <= row["class_form"] <= row["joint_witness"])
        check(row["exact_witnesses"] >= 0)
        check(
            bool(row["exact_witnesses"])
            == bool(row["matches_sha256"])
            == bool(row["exact_witness"])
        )
        for field in ("event_sha256", "pair_sha256", "matches_sha256"):
            if field != "matches_sha256" or row["exact_witnesses"]:
                check(re.fullmatch(r"[0-9a-f]{64}", row[field]))
    return groups


def _verify_groups(tables, events, groups, flags):
    uids = sorted({row["uid"] for row in events})
    check([int(r["uid"]) for r in tables["commitments"]] == uids)
    for record in tables["commitments"]:
        check(record["mode"] == EXPECTED[int(record["uid"])][0])
        for key, value in record.items():
            if key not in ("uid", "mode"):
                check(re.fullmatch(r"[0-9a-f]{64}", value))
    for uid in uids:
        _, n, m = EXPECTED[uid]
        check(sorted(i for u, i in groups if u == uid) == list(range(n)))
        check(sum(len(rows) for (u, _), rows in groups.items() if uid == u) == m)
    check(len(groups) == len(tables["pairs"]))
    for key, row in zip(sorted(groups), tables["pairs"], strict=True):
        siblings = groups[key]
        check(key == (int(row["uid"]), int(row["pair_index"])))
        check({s["pair_sha256"] for s in siblings} == {row["pair_sha256"]})
        check(digest([digest(s) for s in siblings]) == row["event_root_sha256"])
        check(int(row["events"]) == len(siblings))
        check(int(row["directed_events"]) == sum(s["historical_directed"] for s in siblings) > 0)
        check(all(int(row[k]) == max(s[k] for s in siblings) for k in flags))
    check(len({r["event_sha256"] for r in events}) == len(events))
    check(len({r["pair_sha256"] for r in tables["pairs"]}) == len(groups))
    directed = [r for r in events if r["historical_directed"]]
    check(len(events) - len(directed) == int(40 in uids))
    return uids, directed


def _totals(tables, events, flags, groups, uids, directed):
    summaries = {"events": events, "directed_events": directed}
    for kind, keep in (("pairs", False), ("directed_pairs", True)):
        summaries[kind] = [
            {
                "uid": uid,
                **{
                    k: max(s[k] for s in siblings if not keep or s["historical_directed"])
                    for k in flags
                },
            }
            for (uid, _), siblings in groups.items()
        ]
    cells = set()
    classifications = Counter()
    for row in tables["status"]:
        check(int(row["n"]) > 0 and row["classification"] in ("host_status", "status"))
        classifications[row["level"], row["uid"], row["classification"]] += int(row["n"])
    for row in tables["counts"]:
        key = row["level"], row["uid"]
        check(key not in cells)
        cells.add(key)
        scope = [s for s in summaries[row["level"]] if row["uid"] in ("all", str(s["uid"]))]
        check(len(scope) == int(row["n"]) > 0)
        check(all(int(row[k]) == sum(s[k] for s in scope) for k in flags))
        for kind in ("status", "host_status"):
            check(classifications[*key, kind] == len(scope))
    check(len(cells) == 4 * (len(uids) + 1))


def _receipts(tables, uids):
    receipts = {}
    for row in tables["receipts"]:
        uid, population = int(row["uid"]), row["population"]
        check((uid, population) not in receipts and row["mode"] == EXPECTED[uid][0])
        receipts[uid, population] = row
        check(
            sum(int(row[k]) for k in ("class_form", "instance_form", "other_form"))
            == int(row["witnesses"])
        )
        for kind, key in (
            ("class_form", "class_call_receipt"),
            ("instance_form", "instance_receipt"),
        ):
            check(0 <= int(row[key]) <= int(row[kind]))
    check(len(receipts) == 2 * len(uids))
    for uid in uids:
        a, b = receipts[uid, "all_production"], receipts[uid, "historical_site_joint"]
        for k in set(a) - {"uid", "mode", "population"}:
            check(0 <= int(b[k]) <= int(a[k]))


def count_rows(tables):
    events = [
        {k: (v if k in STRINGS else int(v)) for k, v in row.items()} for row in tables["events"]
    ]
    flags = list(tables["counts"][0])[4:]
    groups = _events(events, flags)
    uids, directed = _verify_groups(tables, events, groups, flags)
    _totals(tables, events, flags, groups, uids, directed)
    _receipts(tables, uids)
    return len(groups), len(events), len(directed), uids == list(EXPECTED)
