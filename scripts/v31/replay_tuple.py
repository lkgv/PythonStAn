"""Report guarded tuple queries, preserving conditional callers and observed widths separately."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.isolated_source import MANIFEST
from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.order_report import verify_file
from scripts.v31.replay_micro import read
from scripts.v31.runtime_checks import VERSIONS, seal
from scripts.v31.trial_tables import store
from scripts.v31.tuple_inventory import STEM as PLAN, check
from scripts.v31.tuple_metrics import cells, consumers, index, results
from scripts.v31.tuple_panel import STEM
from scripts.v31.tuple_validation import read_repeats, validate

DYNAMIC = "tuple_observations"


def raw_inputs(folder):
    if not folder:
        return read(STEM), read(DYNAMIC)
    static = folder / "product-static"
    one, two = [seal(static / f"{k}.json") for k in ("one", "two")]
    assert one == two
    return two, read_repeats(folder / "product-dynamic")


def prepare(plan, data):
    check(plan)
    assert data["schedule"] == fingerprint(plan)
    assert set(data["results"]) == {k["label"] for k in plan["inventory"]}
    manifest = json.loads(MANIFEST.read_text())
    for meta in plan["inventory"]:
        detail = data["results"][meta["label"]]
        yield meta, index(meta, detail, manifest), detail


def summary(group, links):
    fields = [
        "unconditional_proved",
        "unconditional_positions",
        "unary_asked",
        "unary_proved",
        "unary_extra",
        "pair_asked",
        "pair_proved",
        "pair_extra",
        "pair_isolated",
        "scheduled",
        "exclusions",
        "display_outcomes",
    ]
    data = {k: sum(r[k] for r in group) for k in fields}
    data.update(
        bodies=len(group),
        old_outer=sum(r["old_sieve"] == 1 for r in group),
        proved_somewhere=sum(
            (r["unconditional_proved"] + r["unary_proved"] + r["pair_proved"]) > 0 for r in group
        ),
        sites=len({(r["project"], r["path"], r["line"], r["column"]) for r in links}),
        consumer_pairs=len({(r["label"], r["path"], r["line"], r["column"]) for r in links}),
        linked_positions=len(
            {(r["label"], r["path"], r["line"], r["column"], r["position"]) for r in links}
        ),
        unique_origin_positions=len(
            {
                (r["label"], r["path"], r["line"], r["column"], r["position"])
                for r in links
                if r["expressions"] == 1
            }
        ),
    )
    return data


def pooled(items, links):
    for name in [*(NAMES[k] for k in DEV), "Dev-6"]:
        for view in ["Production", "All"]:

            def eligible(r, name=name, view=view):
                return (name == "Dev-6" or r["project"] == name) and (
                    view == "All" or r["production"]
                )

            data = summary(list(filter(eligible, items)), list(filter(eligible, links)))
            yield dict(project=name, view=view, **data)


def run(folder=None):
    main, observations = raw_inputs(folder)
    prepared = list(prepare(read(PLAN), main))
    results_by_body = [results(meta, d, t) for meta, t, d in prepared]
    links = [row for meta, t, d in prepared for row in consumers(meta, d, t)]
    queries = [r for meta, t, _ in prepared for r in cells(meta, t)]
    sample = validate(observations, prepared)
    combined = list(pooled(results_by_body, links))
    if folder:
        store(STEM, main)
        store(DYNAMIC, observations)
    for suffix, group in (
        ("", combined),
        ("_bodies", results_by_body),
        ("_uses", links),
        ("_queries", queries),
        ("_profiles", sample),
    ):
        verify_file(PUB / (STEM + suffix + ".csv"), group, bool(folder))
    report(combined, sample)


def report(combined, sample):
    for row in combined[-2:]:
        print(row)
    for v in VERSIONS:
        subset = [r for r in sample if r["version"] == v]
        print(
            v,
            len(subset),
            "trials",
            sum(r["normal"] for r in subset),
            "normal",
            sum(r["verified"] for r in subset),
            "verified",
            sum(r["moved"] for r in subset),
            "cleanup offsets",
        )


if __name__ == "__main__":
    if len(sys.argv) > 2 or not __debug__:
        raise SystemExit("Use assertions with an optional completed experiment root")
    run(Path(sys.argv[1]) if len(sys.argv) == 2 else None)
