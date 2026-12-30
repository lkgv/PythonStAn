"""Distinguish expression-level provenance from a shared pair score."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.anchor_trial import GLOBAL
from scripts.v31.matched import LIMIT
from scripts.v31.native import NAMES
from scripts.v31.native_report import PUB
from scripts.v31.nested_effect import gather
from scripts.v31.nested_trial import CLOCK, LINE, MASKS, SCOPE, STMTS, TASK
from scripts.v31.order_report import verify_file
from scripts.v31.replay_receiver import DECISIONS
from scripts.v31.trial_tables import safe_counts, store, transitions

STEM = "nested_calls"


def verify_code(code):
    assert code["source"] == json.loads(DECISIONS.read_text())[str(TASK)]["source"]
    assert code["names"] == [CLOCK.split(".")[-1], "strftime"]
    assert code["owner"] == CLOCK.rsplit(".", 1)[0]
    assert code["arity"] == [0, 1] and code["parameters"] == 1 and code["decorators"] == 0
    inner, outer = code["locations"]
    assert inner[:4] == outer[:4] and inner[0] == SCOPE and inner[1] == inner[3] == LINE
    assert inner[2] < inner[4] < outer[4]


def marked(item, tag):
    return any(name == CLOCK and k == tag for name, k in item["links"])


def details(code, arm, bits, trial):
    event = trial["detail"]
    assert event["mask"] == bits and bits in MASKS
    assert len(event["items"]) == 2 == len({e["slot"] for e in event["items"]})
    assert event["forwarded"] == LIMIT - bits.count("0")
    rows = []
    for i, e in enumerate(event["items"]):
        assert e["stmt"] == STMTS[i] and list(e["span"]) == list(code["locations"][i])
        assert e["positional"] == code["arity"][i] and e["keywords"] == 0
        assert not e["closed"] and not e["target_closed"] and e["open_ports"] > 0
        assert not set(e["exact"]) & set(e["heuristic"])
        rows.append(
            dict(
                arm=arm,
                mask="keep_" + bits,
                statement=e["stmt"],
                attribute=code["names"][i],
                retained=int(bits[i]),
                forwarded=event["forwarded"],
                arguments=e["positional"],
                heuristic_target=int(CLOCK in e["heuristic"]),
                exact_target=int(CLOCK in e["exact"]),
                ports=e["open_ports"],
                errors="|".join(e["errors"]),
                same_statement_heuristic=int(marked(e, "HeuristicSeed")),
                same_statement_exact=int(marked(e, "Exact")),
                raw_pair_heuristic=int("HeuristicSeed" in trial["raw"]),
                exported_line_heuristic=int("HeuristicSeed" in trial["export"]),
                exported_line_exact=int("Exact" in trial["export"]),
            )
        )
    return rows


def arm_results(code, arm, series, prior):
    assert set(series) == set(MASKS)
    rows = []
    scores = []
    checks = []
    for label in MASKS:
        trial = series[label]
        assert len(bytes.fromhex(trial["seal"])) == 32
        report = trial["changes"]
        assert report["emissions"][0] == prior
        assert set(report["accepted"]) == {LIMIT}
        assert report["emissions"][1]["accepted"] == prior["accepted"]
        assert report["emissions"][1]["receiver"] == trial["receiver"]
        if label == "11":
            assert report["emissions"][1] == prior
        observations = details(code, arm, label, trial)
        assert [x["slot"] for x in series["11"]["detail"]["items"]] == [
            x["slot"] for x in trial["detail"]["items"]
        ]
        rows.extend(observations)
        name = arm + ".keep_" + label
        checks.append(safe_counts(NAMES[TASK], name, report, "global"))
        assert checks[-1]["applied"] <= trial["detail"]["forwarded"]
        scores.extend(transitions(NAMES[TASK], name, report["changes"]))
    return rows, scores, checks


def run(directory=None):
    record = directory is not None
    data = gather(directory) if record else json.loads((PUB / (STEM + ".json")).read_text())
    verify_code(data["code"])
    assert data["observed"] and set(data["arms"]) == set(GLOBAL)
    original = json.loads((PUB / "anchor_global.json").read_text())[str(TASK)]["arms"]
    tables = {"statements": [], "scores": [], "checks": []}
    for arm in GLOBAL:
        prior = original[arm]["emissions"][1]
        rows = arm_results(data["code"], arm, data["arms"][arm], prior)
        for table, detail in zip(tables.values(), rows, strict=True):
            table.extend(detail)
        for a, b in zip(rows[0][::2], rows[0][1::2], strict=True):
            print(
                arm,
                a["mask"],
                "clock edges at inner",
                a["same_statement_heuristic"],
                "outer",
                b["same_statement_heuristic"],
                "line",
                a["exported_line_heuristic"],
            )
    if record:
        store(STEM, data)
    for name, values in tables.items():
        verify_file(PUB / f"{STEM}_{name}.csv", values, record)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) > 2:
        raise SystemExit("Enable assertions and provide an optional trial directory")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
