"""Account for direct await, event-loop ancestor and input-graph coverage separately."""

from __future__ import annotations

from hashlib import sha256

from benchmark.pydysem import evaluate_pydysem as dyn
from scripts.v31.loop_fixtures import panels
from scripts.v31.loop_forecast import MAIN, ROOT_CALLER, predict
from scripts.v31.profile_snapshot import digest
from scripts.v31.runtime_checks import VERSIONS, seal


def read_all(folder):
    forecasts = seal(folder / "forecasts.json")
    native = [seal(folder / f"native-{i}.json") for i in (1, 2)]
    assert forecasts["base"] == native[0] == native[1]
    return dict(lock=forecasts, samples={v: seal(folder / f"sample-{v}.json") for v in VERSIONS})


def check_prediction(data):
    forecast = data["lock"]
    forecasts = forecast["predictions"]
    assert digest(forecast["base"]) == forecast["repeat"]
    assert predict(forecast["base"]) == forecasts
    signature = digest(forecast)
    assert set(data["samples"]) == set(VERSIONS)
    for v, sample in data["samples"].items():
        assert sample["forecasts"] == signature and sample["version"] == v
        assert sample["profiler"] == digest(dyn._PROFILE_RUNNER)
        assert set(sample["rows"]) == set(forecasts)
    return forecasts


def fields(pairs):
    return " | ".join(sorted(b for a, b in pairs))


def work(pairs, caller):
    return {b for a, b in pairs if a == caller and b.startswith("work.")}


def one(label, background, version, receipt, forecast, event):
    assert receipt["source"] == event["source"]
    observed = set(map(tuple, event["pairs"]))
    native = set(map(tuple, receipt["pairs"]))
    assert len(observed) == len(event["pairs"])
    assert len(event["outputs"]) == 1
    helpers = work(observed, ROOT_CALLER)
    direct = work(observed, MAIN)
    additions = set(map(tuple, forecast["additions"]))
    assert all(a == ROOT_CALLER and b.startswith("work.") for a, b in additions)
    expected = {(ROOT_CALLER, t) for t in helpers}
    original = (
        {(ROOT_CALLER, b) for b in work(native, ROOT_CALLER)} if background == "native" else set()
    )
    assert not original & additions
    after = original | additions
    return dict(
        fixture=label,
        background=background,
        version=version,
        observed=len(expected),
        direct_calls=len(direct),
        overlap=len(helpers & direct),
        initial=len(original),
        initial_hits=len(original & expected),
        added=len(additions),
        hits=len(additions & expected),
        over=len(additions - expected),
        remaining=len(expected - after),
        observed_targets=fields(expected),
        added_targets=fields(additions),
        missed_targets=fields(expected - after),
        unsupported_targets=fields(additions - expected),
        events=" | ".join(sorted(r["kind"] for r in forecast["events"])),
    )


def checks(data):
    forecast = check_prediction(data)
    rows = []
    agreement = []
    for label, src in panels():
        receipt = data["lock"]["base"][label]
        assert receipt["inputs"] == digest(src)
        files = sorted((k + ".py", sha256(v.encode("utf8")).hexdigest()) for k, v in src.items())
        assert receipt["source"] == digest(files)
        controls = [data["samples"][v]["rows"][label] for v in VERSIONS]
        a, b = controls
        agreement.append(
            dict(
                fixture=label,
                returns_equal=int(a["outputs"] == b["outputs"]),
                graphs_equal=int(a["pairs"] == b["pairs"]),
            )
        )
        for bg, target in sorted(forecast[label].items()):
            rows.extend(
                one(label, bg, v, receipt, target, event)
                for v, event in zip(VERSIONS, controls, strict=True)
            )
    return rows, agreement


def totals(rows):
    columns = [
        "observed",
        "direct_calls",
        "overlap",
        "initial",
        "initial_hits",
        "added",
        "hits",
        "over",
        "remaining",
    ]
    for version in VERSIONS:
        for background in ("native", "broad"):
            group = [r for r in rows if r["version"] == version and r["background"] == background]
            assert len(group) == 70
            item = {k: sum(x[k] for x in group) for k in columns}
            assert item["initial_hits"] + item["hits"] + item["remaining"] == item["observed"]
            assert item["hits"] + item["over"] == item["added"]
            yield dict(version=version, background=background, examples=len(group), **item)
