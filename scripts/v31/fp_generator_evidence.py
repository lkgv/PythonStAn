"""Cross the two native switches and retain position-level, replayable evidence."""
from __future__ import annotations

import json
import sys

from scripts.v31.fp_domain import digest
from scripts.v31.fp_generator_measure import checked, run
from scripts.v31.fp_micro_interventions import POLICIES
from scripts.v31.fp_micro_scores import RESULT
from scripts.v31.native import write

FILE = RESULT.with_name("generator_evidence.json")
EXAMPLE = "d5_11_asyncio_gather_comprehension_fanout"
ARMS = ("U", "P0", "L")
METHODS = ("probes.DnsProbe.check", "probes.TlsProbe.check")


def build():
    result = {}
    for recipe in POLICIES:
        row, = run(recipe, ARMS, (EXAMPLE,))
        raw = checked(recipe, EXAMPLE, arms=ARMS)
        for a in ARMS:
            row["arms"][a]["states"] = raw[a]["domain"]
            row["arms"][a]["locations"] = {k: raw[a][k] for k in ("raw", "edges")}
        result[recipe] = row
    return result


def receipt(record, recipe, old):
    for key in ("source", "roles", "queries", "selection"):
        assert record["policy"][key] == old["work"]["pair"][key]
    v = record["views"]
    control = recipe in ("corrected", "operator")
    count = 1 if control else 3
    native = 3 if recipe == "both" else 1
    assert record["raw_hits"] == v["joint"]["whole_tp"] == native
    assert v["native"]["whole_tp"] == record["exact"] == count
    assert (v["native"]["whole_fp"], v["native"]["whole_fn"]) == (1, 4 - count)
    assert v["native"]["tp"] == count - 1 and not v["native"]["fp"]
    assert v["native"]["extra"] == [["main.fanout", "probes.run_probe"]]
    assert ["main.entry", "probes.run_probe"] in v["native"]["missing"]
    assert not record["types"]["violations"] and not record["types"]["dead_exits"]
    assert not record["negative"]["false_silences"] and not record["negative"]["missing"]
    assert not record["timing"]["exhausted"]
    return count, native


def positions(x, recipe):
    target = x["targets"]
    assert target["generators"] == ["main.fanout.<locals>.<genexpr>"]
    assert bool(target["consumed"]) == (recipe in ("star", "both"))
    assert target["operators"] == int(recipe in ("operator", "both"))
    checks = [["probes.run_probe", name, 16, "Exact"] for name in METHODS]
    assert target["invocations"] == ({"66": checks} if recipe == "both" else {})
    for k, rows in x["locations"].items():
        demand = ["main.fanout", target["generators"][0], 7, "HeuristicSeed"]
        assert (demand in rows) == bool(target["consumed"])
        for loc in checks:
            assert (loc in rows) == (recipe == "both" or (k == "edges" and recipe == "star"))


def verify(data):
    old, = [r for r in json.loads(RESULT.read_text()) if r["uid"] == EXAMPLE]
    base = data["corrected"]
    assert set(data) == set(POLICIES)
    for key in POLICIES:
        row = data[key]
        assert row["uid"] == EXAMPLE and row["reference"] == 4 and row["truth"] == base["truth"]
        assert row["recipe"] == key and not row["display"]
        assert set(row["arms"]) == set(ARMS)
        for a, r in row["arms"].items():
            positions(r, key)
            hit, joint = receipt(r, key, old["arms"][a])
            # The input choices are fixed. The solver before layer collapse is an outcome.
            baseline = base["arms"][a]
            assert digest(r["states"]["before"]) == r["policy"]["before"]
            assert r["policy"] == dict(baseline["policy"], before=r["policy"]["before"])
            for name in ("operator", "received", "count", "proposed"):
                assert r[name] == baseline[name]
            print(key, a, hit, joint, r["negative"]["retained_decoys"], r["types"]["closed"],
                  r["timing"]["cpu_ns"], r["timing"]["wall_s"])
    print("12 runs", digest(data))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use assertions and optionally --build for private inputs")
    rows = build() if sys.argv[1:] else json.loads(FILE.read_text())
    verify(json.loads(json.dumps(rows)))
    if sys.argv[1:]:
        write(FILE, rows)
