"""Reconcile type coverage, reachability and both references without changing solver inputs."""
from __future__ import annotations

from collections import Counter
import json

from scripts.v31.fp_dev_inclusion import classify_external, executed, findings, observations
from scripts.v31.fp_dev_score import panel_for
from scripts.v31.fp_directory import WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_inclusion import audit, counts, inventory
from scripts.v31.fp_silence import NEG, join
from scripts.v31.native import DEV, canonical, truth_for
from scripts.v31.s3_graph import included
from scripts.v31.s3_panel import driver
from scripts.v31.s3_sources import PANEL
from scripts.v31.s3_truth import observations as fresh


def reference(base, uid, mode, mro, folder):
    if uid in PANEL:
        data = json.loads((base / f"truth/{uid}.json").read_bytes())
        obs = fresh(data, uid, mro)
        # CPython co_positions uses start/end lines followed by start/end columns.
        obs["expression"] = {(u, l, x, h, y, v) for u, l, h, x, y, v in obs["expression"]}
        obs["spans_in"] = "all_aligned"
    else:
        assert uid in DEV
        obs = observations(folder, uid)
        observed = panel_for(uid, None, mode, cache=WORK/"coordinates80")
        obs["expression"] = {(*item["span"], canonical(q)) for item in observed.values()
                             for q in item["targets"]}
        obs["archive"] = truth_for(uid)[0]
        obs["spans_in"] = "locked_offer_subset"
    return obs


def type_rows(row, shape, obs):
    rows = audit(shape, obs["types"], obs["evidence"], inventory(row))
    for r in rows:
        r["production"] = not driver(row["uid"], r["site"][0])
    return rows


def _flags(keep, resolved):
    return [r for r in findings(keep) if r["dead"] or (r["missed"] and tuple(r["site"]) not in resolved)]


def summarize_types(rows, shape, obs, mode, view):
    keep = [r for r in rows if view == "All" or r["production"]]
    nominals = classify_external(keep, obs["external"], shape) if mode == "library" else []
    resolved = {tuple(r["site"]) for r in nominals}
    closed = {tuple(r["site"]) for r in keep if r["state"] == "closed"}
    escaped = {tuple(r["site"]) for r in obs["panel"]}
    failures = _flags(keep, resolved)
    states = Counter(r["state"] for r in keep if tuple(r["site"]) in escaped)
    result = counts(keep, False)
    result.update(residual=result["closed_violations"]-len(resolved), external=len(resolved),
                  escaped_closed=len(escaped & closed), escaped_open=states["open"],
                  escaped_absent=states["absent"])
    assert result["residual"] >= 0
    return result, dict(closed=sorted(closed), flags=failures, resolved=nominals,
                        original=findings(keep), digest=digest(keep))


def _policies(output, row, programs, view):
    uid = row["uid"]
    policies = row["projection"]["policies"]
    for method, data in policies.items():
        bad = {canonical(q) for q, v in data.items() if v == NEG and included(uid, view, q)}
        missed = sorted(bad & programs["combined"])
        eligible = {canonical(q) for q in data if included(uid, view, q)}
        nested = sum(".<locals>." in q for q in bad)
        private = sum(".<locals>." not in q and q.rsplit(".", 1)[-1].startswith("_")
                      and not q.rsplit(".", 1)[-1].startswith("__") for q in bad)
        output[method + "_policy"] = dict(
            retained=len(bad), nested=nested, private=private, checked=len(eligible & programs["combined"]),
            false_silence_count=len(missed), missed=missed, digest=digest(sorted(bad)),
        )


def negatives(row, obs, view):
    uid = row["uid"]
    sets = executed(obs, obs["archive"], row["mode"])
    programs = {k: {n for n in v if included(uid, view, n)} for k, v in sets.items()}
    stage = "after" if row["verify_negatives"] else "before"
    output = {}
    for name, reach in (("native", row["reach"]), ("all_functions", row["projection"]["functions"])):
        subset = {k: {q: v for q, v in reach[k].items() if included(uid, view, q)}
                  for k in ("before", "after")}
        subset["withdrawn"] = reach["withdrawn"]
        output[name] = {}
        for kind in ("cpython", "archived", "combined", "sensitivity"):
            result = join(subset, programs[kind])[stage]
            omitted = result.pop("unclassified")
            output[name][kind] = dict(result, omitted=len(omitted), missing=digest(omitted))
    _policies(output, row, programs, view)
    return output
