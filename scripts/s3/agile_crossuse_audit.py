"""Rebuild and check the S6D20 public aggregates without model access.

'collect' takes a private research directory containing completed, separately
scored, signed development cells. 'verify' only uses public aggregates.
Neither entry point imports the solver, opens a cache or runs a benchmark.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

PUBLIC = Path(__file__).resolve().parents[2] / "artifacts/v31/public"
NATIVE = PUBLIC / "scale3_agile_crossuse_native.csv"
PICKS = PUBLIC / "scale3_agile_crossuse_candidates.csv"
GETTERS = PUBLIC / "scale3_agile_ordered_candidates.csv"
E5 = "72fa2ad709a930e74dd869492fe713a195812f9d6e2ac3632f0e3aa4e9a62a03"
IDS = (6, 15, 17, 23, 28, 39, 40, 41, 46)
TAGS = (
    "role01",
    "producer02",
    "chain03",
    "base03",
    "widgets04",
    "cross04a",
    "cross04b",
    "cross04c",
    "cross04d",
)
PANEL = ("Model", "Allocate", "Scan", "Hash", "Core", "AllocateCore", "Wide", "AllocateWide")
FIELDS = (
    "labels",
    "exported_hits",
    "exported",
    "exact_hits",
    "raw_hits",
    "joint_hits",
    "linked_hits",
    "closed",
    "raw_flags",
    "residual",
    "negatives",
    "false_silences",
    "dead",
    "expression_labels",
    "expression_raw",
    "expression_closed",
)
R1 = "f83b4b270fa31916409d08b4844949b4ae5e46c3825d565f4db7d04c194ce2b9"


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, rows):
    data = list(rows)
    with path.open("w", newline="", encoding="utf8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)
    print(path.name, len(data), digest(path), flush=True)


def cells(root):
    for tag in TAGS:
        manifest = root / "snapshots" / tag / "seal.json"
        if not manifest.is_file():
            continue
        plan = read(manifest)
        seal = digest(manifest)
        for uid, mode, arm in sorted(plan["cells"]):
            assert (
                uid in IDS
                and mode in ("full", "library")
                and arm in ("Skip", "Legacy", "P0", "Model", "Allocate", "Scan", "Widget")
            )
            name = f"{uid}.{arm}"
            here = root / "scores" / tag / mode
            score = next(
                (
                    here / f"{name}.{s}.json"
                    for s in ("base", "solo")
                    if (here / f"{name}.{s}.json").is_file()
                ),
                None,
            )
            if score is None:
                continue
            grade = read(score)
            receipt = root / "probes" / tag / mode / f"{name}.json"
            assert digest(receipt) == grade["sha"]
            a = read(receipt)
            assert (a["uid"], a["mode"], a["label"], a["seal"]) == (uid, mode, arm, seal)
            assert a["settled"] and not a["exhausted"]
            stats = grade["measures"]
            data = stats["Production"]
            allfiles = stats.get("All", {})
            meta = a["meta"]
            count = a["check_counts"]
            row = dict(
                experiment=tag,
                uid=uid,
                mode=mode,
                arm=arm,
                offers=meta["offered"],
                paths=meta.get("producer_count", meta.get("role_count", 0)),
                cpu_ns=a["cpu_ns"],
                process_ns=a["process_ns"],
                witness_ns=count.get("cpu_ns", 0),
                events=len(a["events"]),
                event_exact=sum(r[4] == "Exact" for r in a["events"]),
                solve_exhausted=int(a["exhausted"]),
                witness_exhausted=count.get("exhausted", 0),
            )
            row.update({key: data[key] for key in FIELDS})
            row.update(
                {
                    "all_" + key: allfiles.get(key, "")
                    for key in (
                        "closed",
                        "raw_flags",
                        "residual",
                        "negatives",
                        "false_silences",
                        "dead",
                    )
                }
            )
            diff = grade.get("delta", {})
            for key in ("exported", "exact", "joint"):
                row.update(
                    {
                        key + "_" + col: v
                        for col, v in zip(
                            ("added", "removed", "gain", "loss"),
                            diff.get(key, [""] * 4),
                            strict=True,
                        )
                    }
                )
            row.update(
                frame_sha=grade["eq"]["frames"],
                type_sha=grade["eq"]["types"],
                engine_sha=plan["engine"],
                input_sha=a["source_sha256"],
                labels_sha=grade["labels"],
                receipt_sha=grade["sha"],
                score_sha=digest(score),
                seal_sha=seal,
            )
            yield row


def selections(root, *, wave="04"):
    assert wave in ("04", "05")
    key, slug = (R1, "e4r") if wave == "04" else (E5, "e5")
    assert digest(PUBLIC / f"scale3_agile_{slug}_lock.json") == key
    for u in IDS:
        store = root / "diagnostic"
        xg = read(store / f"post_{u}_s6xg.json")
        p = read(store / f"post_{u}_s6p.json")
        gold = set(map(tuple, xg["ids"]))
        early = set(map(tuple, p["E"]))
        later = set(map(tuple, xg["E"]))
        address = read(root.parent / f"d-analysis-score/original850_{u}.json")["direct"]
        direct = {(r[0], tuple(r[1:-1]), r[-1]) for r in address}
        pool = read(root / f"bridge{wave}/{u}.json")

        def loc(r):
            return (
                r["h"],
                tuple(r["z"]),
                r.get("k", "ordered"),
                r.get("wire", r.get("owner")),
                r["target"],
            )

        universe = set(map(loc, pool["eligible"]))
        arms = {}
        for k in PANEL:
            file = root / f"sketch{wave}/{u}.{k}.json"
            doc = read(file)
            assert (doc["uid"], doc["arm"], doc["lock"]) == (u, k, key)
            chosen = set(map(loc, doc["rows"]))
            assert chosen <= universe and len(chosen) == len(doc["rows"])
            assert k != "Scan" or chosen == universe
            pairs = {(h, t) for h, z, kind, wire, t in chosen}
            aligned = {(h, t) for h, z, kind, wire, t in chosen if (h, z, t) in direct}
            assert len(pairs) == len(chosen)
            arms[k] = (pairs, aligned, file)
        assert len(arms["Model"][0]) == len(arms["Allocate"][0])
        for k, (pairs, aligned, file) in arms.items():
            wins = pairs - arms["Allocate"][0]
            losses = arms["Allocate"][0] - pairs
            yield dict(
                uid=u,
                arm=k,
                labels=len(gold),
                offers=len(pairs),
                hits=len(pairs & gold),
                aligned=len(aligned & gold),
                beyond_s6p=len((pairs - early) & gold),
                beyond_s6xg=len((pairs - later) & gold),
                added=len(wins),
                removed=len(losses),
                gain=len(wins & gold),
                loss=len(losses & gold),
                directions_sha=digest(file),
            )


def parse(path):
    with path.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


def check_picks(path):
    picks = parse(path)
    assert len(picks) == len(IDS) * len(PANEL)
    byid = {(int(r["uid"]), r["arm"]): r for r in picks}
    for u in IDS:
        base = byid[u, "Allocate"]
        for arm in PANEL:
            r = byid[u, arm]
            if arm in ("Model", "Hash", "Allocate"):
                assert r["offers"] == base["offers"]
            assert (
                0 <= int(r["aligned"]) <= int(r["hits"]) <= min(int(r["labels"]), int(r["offers"]))
            )
            for qty, up, down in (("offers", "added", "removed"), ("hits", "gain", "loss")):
                assert int(r[qty]) - int(base[qty]) == int(r[up]) - int(r[down])
    return byid


def payment_groups():
    return {
        "E1": ["01"],
        "E2": ["02"],
        "E3": ["03"],
        "E4": ["0401"] + [f"04r{i:02}" for i in range(1, 12)],
        "E5": ["0501"],
    }


def check_payments():
    attempts = set()
    paid = 0
    for group, files in payment_groups().items():
        rows = [r for tag in files for r in parse(PUBLIC / f"scale3_agile_sketch{tag}_cost.csv")]
        assert all(
            int(r["uid"]) in IDS and r["model"] == "deepseek-flash" and r["status"] != "pending"
            for r in rows
        )
        assert all(0 <= int(r["estimate"]) <= int(r["peak"]) <= int(r["held"]) for r in rows)
        numbers = {int(r["attempt"]) for r in rows}
        assert not (numbers & attempts) and len(numbers) == len(rows)
        attempts.update(numbers)
        cost = sum(int(r["peak"]) for r in rows)
        print(group, len(rows), "attempts", cost, "nano-USD")
        paid += cost
    assert attempts == set(range(5244, 7093))
    assert paid == 12_826_036_488 and paid + 47_706_986_082 <= 200_000_000_000


def verify():
    byid = check_picks(PICKS)
    check_picks(GETTERS)
    check_payments()
    allrows = parse(NATIVE)
    seen = set()
    batches = defaultdict(dict)
    order = Counter()
    for r in allrows:
        tag, uid, mode, arm = r["experiment"], int(r["uid"]), r["mode"], r["arm"]
        assert tag in TAGS and uid in IDS and mode in ("full", "library")
        assert r["receipt_sha"] not in seen
        seen.add(r["receipt_sha"])
        batch = batches[tag, uid, mode]
        assert arm not in batch
        batch[arm] = r
        order[tag] += 1
        assert int(r["joint_hits"]) <= min(int(r["exact_hits"]), int(r["raw_hits"]))
        assert (
            int(r["exact_hits"])
            <= int(r["exported_hits"])
            <= min(int(r["exported"]), int(r["labels"]))
        )
        for col in (
            "residual",
            "false_silences",
            "dead",
            "solve_exhausted",
            "all_residual",
            "all_false_silences",
            "all_dead",
        ):
            assert r[col] in ("", "0"), (tag, uid, arm, col)
        assert all(
            len(val) == 64 and int(val, 16) >= 0 for key, val in r.items() if key.endswith("_sha")
        )
        if tag.startswith("cross") and arm != "Skip":
            assert r["offers"] == byid[uid, arm]["offers"]
    check_groups(batches)
    print("Checked", len(allrows), "native receipts and", 2 * len(byid), "selections", dict(order))


def check_groups(batches):
    for batch in batches.values():
        for col in ("seal_sha", "engine_sha", "input_sha", "labels_sha", "type_sha", "frame_sha"):
            assert len({row[col] for row in batch.values()}) == 1, col
        if "Model" in batch and "Allocate" in batch:
            assert all(batch["Model"][k] == batch["Allocate"][k] for k in ("offers", "paths"))
        first = next((batch[v] for v in ("P0", "Skip", "Legacy") if v in batch), None)
        if first:
            for row in batch.values():
                if not row["exported_added"]:
                    continue
                for col in ("exported", "exact", "joint"):
                    assert int(row[col + "_hits"]) - int(first[col + "_hits"]) == (
                        int(row[col + "_gain"]) - int(row[col + "_loss"])
                    )


if __name__ == "__main__":
    assert __debug__
    if len(sys.argv) == 3 and sys.argv[1] == "collect":
        folder = Path(sys.argv[2]).resolve()
        write(NATIVE, cells(folder))
        write(PICKS, selections(folder))
        write(GETTERS, selections(folder, wave="05"))
    else:
        assert sys.argv[1:] == ["verify"]
    verify()
