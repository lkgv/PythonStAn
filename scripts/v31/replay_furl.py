"""Check two directions of an actual proposal change and a controlled interaction."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.furl_bridge import ARMS, TARGET, TICKET
from scripts.v31.furl_choice import CHILD, CHOICE, HOST, SUPPORTED, UID
from scripts.v31.furl_effect import setting, summarize
from scripts.v31.furl_grid import grid
from scripts.v31.indirect import VIEWS
from scripts.v31.intervention import validate
from scripts.v31.matched import GUARD_MS, LIMIT
from scripts.v31.native import write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_receiver import DECISIONS

SETTINGS = ("global", "local")


def observations():
    offers = json.loads(DECISIONS.read_text())[str(UID)]["offers"]
    by_key = {x["key"]: x for x in offers}
    for key, first, last in ((TICKET, TARGET, TARGET), (CHOICE, HOST, CHILD)):
        item = by_key[key]
        assert (item["static"], item["model"], item["protected"]) == (first, last, False)


def verify_condition(mode, budget, safety):
    cap = LIMIT if mode == "local" else 0
    assert budget["scheduled"] == budget["visited"] == cap
    assert not budget["deferred"]
    assert budget["cpu_limit_ms"] == (GUARD_MS if cap else 0)
    assert budget["cpu_used_ms"] <= budget["cpu_limit_ms"]
    assert 0 < safety["checked"] <= safety["universe"] and not safety["false_silences"]


def verify_single(mode, arm, row):
    validate(row["effects"])
    assert row["source"] + row["fallback"] == LIMIT
    assert row["input"]["accepted"] != row["output"]["accepted"]
    assert (row["old"]["target"], row["new"]["target"]) == setting(arm)
    for r in (row["old"], row["new"]):
        assert not r["anchor_closed"] and r["ports"] > 0
        assert r["kind"] == ["BoundMethod"] and r["action"] == "coarse"
        assert "HeuristicSeed" in r["raw"] and "HeuristicSeed" in r["export"]
    for q, safety in zip(row["budget"], row["safety"], strict=True):
        verify_condition(mode, q, safety)
    if row["input"]["types"] == row["output"]["types"]:
        assert row["changes"]["types"]["removed"] == row["changes"]["types"]["added"] == 0


def verify_metrics(metrics):
    assert set(metrics) == set(VIEWS)
    for r in metrics.values():
        assert 0 <= r["short"] <= r["long"] <= r["indirect5"]
        assert r["indirect3"] <= r["indirect5"] and r["indirect5_exact"] <= r["indirect5"]
        assert r["exact_hits"] <= r["hits"] <= r["exports"]
        assert r["closed_typed"] <= r["typed"]
        if r["chain"]:
            assert 1 < len(r["chain"]) <= 6 and r["chain"][0] == HOST and r["chain"][-1] == TARGET


def check_arm(mode, arm, cases, pair):
    assert set(cases) == {"00", "01", "10", "11"}
    for flags, c in cases.items():
        active, model = map(int, flags)
        assert c["choice"]["target"] == (CHILD if model else HOST)
        ref = "input" if model == (arm == "O2") else "output"
        assert c["receipts"]["accepted"] == pair[ref]["accepted"]
        assert c["adapter"]["action"] == ("coarse" if active else "plain")
        verify_condition(mode, c["budget"], c["safety"])
        verify_metrics(c["metrics"])
        if active:
            assert c["receipts"] == pair[ref]
            for view, row in c["metrics"].items():
                points = pair["effects"][view]["before" if ref == "input" else "after"]
                for k in ("hits", "exports", "exact_hits", "closed_typed", "typed"):
                    assert row[k] == points[k]
                assert row["indirect5"] == points["supported"]


def verify_binding(cases):
    for k in ("0", "1"):
        prior, candidate = cases["0" + k], cases["1" + k]
        assert prior["receipts"]["accepted"] == candidate["receipts"]["accepted"]
        validate(candidate["binding_effect"])
        for view in VIEWS:
            checked = candidate["binding_effect"][view]
            for key, value in (("before", prior), ("after", candidate)):
                actual = value["metrics"][view]
                assert all(
                    checked[key][field] == actual[field]
                    for field in ("hits", "exports", "exact_hits", "typed", "closed_typed")
                )
                assert checked[key]["supported"] == actual["indirect5"]
                assert checked[key]["exact_supported"] == actual["indirect5_exact"]


def compact(mode, arm, cases):
    for flags, cell in sorted(cases.items()):
        active, model = map(int, flags)
        for view in VIEWS:
            x = cell["metrics"][view]
            yield dict(
                stage=mode,
                background=arm,
                view=view,
                bound997=active,
                target1402="Fragment.remove" if model else "furl.remove",
                linked=int(x["direct"]),
                loaded=int(x["bridge"]),
                distance_to_load=len(x["chain"]) - 1 if x["chain"] else None,
                **{
                    k: x[k]
                    for k in (
                        "short",
                        "long",
                        "indirect3",
                        "indirect5",
                        "indirect5_exact",
                        "hits",
                        "exports",
                        "exact_hits",
                        "typed",
                        "closed_typed",
                    )
                },
                checked=cell["safety"]["checked"],
                negatives=cell["safety"]["negatives"],
                visits=cell["budget"]["visited"],
            )


def interact(cases, view, metric):
    values = {k: v["metrics"][view][metric] for k, v in cases.items()}
    off = values["01"] - values["00"]
    on = values["11"] - values["10"]
    return off, on, on - off


def verify(mode, raw):
    assert set(raw["changes"]) == set(SUPPORTED if mode == "local" else ARMS)
    assert set(raw["interaction"]) == set(ARMS)
    for arm, row in raw["changes"].items():
        verify_single(mode, arm, row)
    rows = []
    for arm in ARMS:
        cases = raw["interaction"][arm]
        check_arm(mode, arm, cases, raw["changes"][arm])
        verify_binding(cases)
        rows.extend(compact(mode, arm, cases))
        delta = interact(cases, "Production", "long")
        print(
            "Furl",
            mode,
            arm,
            "five-hop source choice gains without/with binding and difference",
            *delta,
        )
    return rows


def run(mode, directory=None):
    observations()
    path = PUB / f"furl_{mode}.json"
    if directory:
        raw = dict(
            changes=summarize(directory / "reversal", mode), interaction=grid(directory, mode)
        )
    else:
        raw = json.loads(path.read_text())
    rows = verify(mode, raw)
    if directory:
        if path.exists() and fingerprint(raw) != fingerprint(json.loads(path.read_text())):
            raise ValueError("Changed measurements")
        write(path, raw)
    verify_file(PUB / f"furl_{mode}.csv", rows, directory is not None)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (2, 3) or sys.argv[1] not in SETTINGS:
        raise SystemExit("Specify global or local. Optional private evidence folder")
    run(sys.argv[1], Path(sys.argv[2]) if len(sys.argv) == 3 else None)
