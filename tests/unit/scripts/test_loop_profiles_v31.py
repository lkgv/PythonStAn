"""The two import spellings are paired mechanism tests, not independent projects."""

from __future__ import annotations

import json

import pytest
from scripts.v31.loop_fixtures import panels
from scripts.v31.loop_forecast import fallback, predict
from scripts.v31.loop_scores import check_prediction, checks, totals
from scripts.v31.native_report import PUB
from scripts.v31.profile_snapshot import digest
from scripts.v31.runtime_checks import VERSIONS


def records():
    return json.loads((PUB / "loop_events_probes.json").read_text())


def test_source_prediction_and_observation_accounting():
    data = records()
    rows, compared = checks(data)
    assert len(compared) == 70 and len(rows) == 280
    assert all(r["returns_equal"] and r["graphs_equal"] for r in compared)
    for r in totals(rows):
        assert r["observed"] == 58 and r["direct_calls"] == 22 and r["overlap"] == 10
        assert r["hits"] == (36 if r["background"] == "native" else 40)
        assert r["initial"] == r["over"] == 0


def test_import_alias_consistency_and_both_inputs():
    data = records()["lock"]
    assert len(data["base"]) == 70
    assert predict(data["base"]) == data["predictions"]
    programs = dict(panels())
    for name, bundle in data["predictions"].items():
        if not name.endswith(".modules"):
            continue
        other = name.replace(".modules", ".members")
        assert programs[name]["app"] != programs[other]["app"]
        assert fallback(programs[name]) == fallback(programs[other])
        for mode in ("native", "broad"):
            assert bundle[mode]["additions"] == data["predictions"][other][mode]["additions"]


@pytest.mark.parametrize(
    "field", ["forecasts", "profiler", "version", "rows", "one", "original", "base", "links"]
)
def test_refuse_overwritten_or_incomplete_receipts(field):
    data = records()
    sample = data["samples"][VERSIONS[0]]
    lock = data["lock"]
    if field == "one":
        del data["samples"][VERSIONS[1]]
    elif field == "original":
        lock["predictions"]["once.members"]["native"]["original"] = None
    elif field == "base":
        lock["base"].pop("done.modules")
    elif field == "links":
        lock["base"]["task.members"]["pairs"] = []
        lock["repeat"] = digest(lock["base"])
    elif field == "rows":
        del sample[field]["inline.modules"]
    else:
        sample[field] = None
    with pytest.raises(AssertionError):
        check_prediction(data)


def test_executed_content_must_match_the_prediction():
    sample = records()
    for section in sample["samples"].values():
        section["rows"]["done.members"]["source"] = "bad"
    with pytest.raises(AssertionError):
        checks(sample)
