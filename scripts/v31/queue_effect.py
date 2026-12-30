"""Contrast gains and losses against a menu intervention without using labels in routing."""

from __future__ import annotations

from scripts.v31.matched import LIMIT
from scripts.v31.native import pairs, truth_for
from scripts.v31.native_report import exact, fingerprint, valid
from scripts.v31.queue_attribution import classify, contrast, layers
from scripts.v31.queue_cost import inventory, read, record

UID = 23
TREATMENTS = ("H", "AO2", "AO2_hmenu")


def origin(record, token):
    return [i for i, row in enumerate(record["work"], start=1) if token in row["plus"]]


def flags(pair, raw, record):
    token = fingerprint(pair)
    return dict(
        present=pair in pairs(raw["edges"]),
        exact=pair in exact(raw, "All"),
        raw=pair in pairs(raw["raw"]),
        first_added=origin(record, token),
    )


def describe(change, output, records):
    pair = change["caller"], change["target"]
    details = {}
    for name in ("reference", "counterpart"):
        s = change[name]
        details[name] = {
            k: s[k]
            for k in (
                "global_raw",
                "global_export",
                "final_raw",
                "final_export",
                "exact",
                "local_selected",
            )
        }
    return dict(
        id=fingerprint(pair),
        production=change["production"],
        call=pair if change["production"] else None,
        direction=change["direction"],
        group=classify(change),
        **details,
        stages={a: flags(pair, output[a], records[a]) for a in TREATMENTS},
    )


def by_arm(root, reference):
    inputs = {}
    records = {}
    for name in TREATMENTS:
        arm = name.split("_")[0]
        here = root / name
        output = read(here, "output")
        assert output["uid"] == UID and output["arm"] == arm
        global_only, final = reference[arm]
        records[name] = record(here, read(here, "schedule"), output, final, global_only)
        inputs[name] = output
    return inputs, records


def compact(raw):
    return {k: fingerprint(raw[k]) for k in ("accepted", "raw", "types", "edges")}


def extra(pair):
    return dict(id=fingerprint(pair), production=valid("Production", pair))


def generate(root):
    # Keep the post-solve dependency local. It never participates in menu selection.
    from scripts.v31.intervention import study

    reference = {arm: layers(UID, arm) for arm in ("H", "AO2", "S2")}
    output, receipts = by_arm(root, reference)
    observed, _ = truth_for(UID)
    initial = contrast(reference["H"], reference["AO2"], observed)
    selector = contrast(reference["H"], reference["S2"], observed)
    cases = [describe(row, output, receipts) for row in initial]
    h, a, test = (output[t] for t in TREATMENTS)
    base, new, exchange = (pairs(x["edges"]) & observed for x in (h, a, test))
    assert {r["id"] for r in cases} == {fingerprint(p) for p in base ^ new}
    return dict(
        project=UID,
        limit=LIMIT,
        menus={k: inventory(v[0]) for k, v in reference.items()},
        global_controls={a: compact(v[0]) for a, v in reference.items()},
        observations=fingerprint(sorted(observed)),
        counterfactual=receipts,
        studies=dict(
            base=study(h, a, observed),
            exchange=study(a, test, observed),
            residual=study(h, test, observed),
            source_only=study(h, reference["S2"][1], observed),
        ),
        cases=cases,
        source_changes=[
            dict(
                id=fingerprint((e["caller"], e["target"])),
                direction=e["direction"],
                group=classify(e),
                production=e["production"],
            )
            for e in selector
        ],
        more=[extra(e) for e in sorted(exchange - (base | new))],
        missing=[extra(e) for e in sorted((base & new) - exchange)],
    )
