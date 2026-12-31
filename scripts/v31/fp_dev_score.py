"""Score only validated paired receipts. The solver never imports this module."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.fp_dev_alignment import alignment, placement
from scripts.v31.fp_dev_graphs import direct, resource
from scripts.v31.fp_dev_inclusion import executed, model_shape, negative_safety, observations, type_safety
from scripts.v31.fp_dev_menu import FILE as CHOICES
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_library import library
from scripts.v31.fp_matrix import MAIN, SENSITIVITY
from scripts.v31.fp_pairs import check_plans, read
from scripts.v31.fp_silence import summarise
from scripts.v31.input_audit import files
from scripts.v31.native import DEV, NAMES, truth_for, write

PAIRED = ("P0", "L", "C0", "CL")
STAGES = ("targets", "placed", "admitted", "native", "exported", "related")


def panel_for(uid, positions, mode, cache=None):
    if cache is None:
        panel = alignment(uid, positions, mode)
    else:
        panel = json.loads((cache / mode / f"{uid}.json").read_text())
    upstream = {x["key"]: x for x in json.loads(CHOICES.read_text()) if x["project"] == uid}
    for item in panel.values():
        expected = upstream.pop(item["key"])
        for k in ("original", "choices", "targets", "either", "first", "static"):
            assert item[k] == expected[k]
    assert not upstream
    return panel


def funnels(data, panel):
    gold = {t["key"]: set(t["targets"]) for t in panel.values()}
    for arm, row in data.items():
        if arm in ("B", "U"):
            continue
        sites = placement(panel, row)
        totals = {}
        for name in STAGES:
            selected = {k: set(v[name]) for k, v in sites.items()}
            totals[name] = dict(
                sites=sum(bool(x) for x in selected.values()), atoms=sum(map(len, selected.values())),
                matched=sum(bool(gold[k] & x) for k, x in selected.items()),
                supported=sum(len(gold[k] & x) for k, x in selected.items()),
            )
        assert totals["placed"]["atoms"] == row["stats"].get("accepted source atoms", 0)
        yield arm, dict(stages=totals, sites=sites, trace=digest(sites))


def extra(row, programs):
    if "projection" not in row or "functions" not in row["projection"]:
        return None
    rec = row["projection"]
    all_reach = dict(row, reach=rec["functions"])
    table = negative_safety(all_reach, programs)
    result = {}
    for name, verdicts in rec["policies"].items():
        expanded = dict(before=verdicts, after=verdicts, withdrawn=[])
        pseudo = dict(reach=expanded, verify_negatives=True)
        r = summarise(pseudo, programs["combined"])
        result[name] = {k: v for k, v in r["after"].items() if k != "unclassified"}
    return dict(sources=rec["sources"], functions=table, library=result)


def arm_evidence(row, mode, obs, model, programs):
    return dict(resources=resource(row), types=type_safety(row, model, obs, mode),
                reach=negative_safety(row, programs), supplemental=extra(row, programs),
                graph=digest(row["edges"]), raw=digest(row["raw"]),
                policy=row.get("invocation_study", "original"))


def verify_inputs(data, uid, mode):
    assert {"P0", "L"} <= data.keys()
    if data.keys() & {"CL", "C0"}:
        assert set(PAIRED) <= data.keys()
    check_plans(data)
    path = MASK / str(uid)
    if mode == "library":
        path = library(uid, path)
    source = digest(files(path))
    assert all(r["source_sha256"] == source for r in data.values())
    policy = {r.get("invocation_study", "original") for r in data.values()}
    assert len(policy) == 1
    return source


def reference_panel(uid, mode, traces):
    truth = truth_for(uid)[0]
    obs = observations(traces, uid)
    model = model_shape(uid, mode)
    programs = executed(obs, truth, mode)
    return truth, obs, model, programs


def compare(uid, mode, data, source, panel, references):
    truth, obs, model, programs = references
    graph, transitions = {}, {}
    for view in (("Production", "All") if mode == "full" else ("Production",)):
        graph[view], transitions[view] = direct(data, view, truth, obs["trace"]["both"])
    arms = {a: arm_evidence(r, mode, obs, model, programs) for a, r in data.items()}
    return dict(
        uid=uid, project=NAMES[uid], mode=mode, source=source, universe=digest(model),
        captures=obs["metadata"], measured_sites=len(obs["types"]), either_sites=obs["all_sites"],
        arms=arms, direct=graph, changed=transitions, panel=dict(funnels(data, panel)),
        trace_counts={k: len(v) for k, v in obs["trace"].items()},
        execution_counts={k: len(v) for k, v in programs.items()},
    )


def trial(uid, mode, traces, positions, *,
          folder="matrix", arms=None, cache=None, secondary=None):
    if mode not in ("full", "library") or uid not in DEV:
        raise ValueError((uid, mode))
    if arms is None:
        arms = MAIN + SENSITIVITY if mode == "full" else MAIN
    data = read(WORK / folder / mode, uid, arms)
    if secondary:
        assert folder == "matrix"
        overlay(data, WORK / secondary / mode, uid)
    source = verify_inputs(data, uid, mode)
    panel = panel_for(uid, positions, mode, cache)
    refs = reference_panel(uid, mode, traces)
    return compare(uid, mode, data, source, panel, refs)


def same_publication(a, b):
    """Require equivalence on everything except measured resource use."""
    assert set(b) == set(a) | {"invocation_study", "projection"}
    assert b["invocation_study"] == "original"
    for k in a:
        if k in ("cpu_ns", "solver_s", "total_s", "elapsed_s"):
            continue
        if k == "local_budget":
            left, right = (dict(t[k]) for t in (a, b))
            del left["cpu_used_ms"], right["cpu_used_ms"]
            assert left == right, (k, left, right)
            continue
        assert a[k] == b[k], (a["uid"], a["arm"], k)


def overlay(data, path, uid):
    repeats = read(path, uid, PAIRED)
    for a, b in repeats.items():
        same_publication(data[a], b)
        p = b["projection"]
        assert p["policies"]["closed"] == b["reach"]["after"]
        for step in ("before", "after"):
            assert b["reach"][step].items() <= p["functions"][step].items()
    for a, b in repeats.items():
        data[a] = dict(data[a], projection=b["projection"])


def brief(result):
    for arm, r in result["arms"].items():
        direct = result["direct"]["Production"][arm]
        graph = direct["graph"]
        check = r["types"]["types"]["summary"]
        reach = r["reach"]["combined"]
        print(result["project"], result["mode"], arm,
              *(graph[k] for k in ("observed", "hits", "exports", "exact_hits")),
              "5-hop", direct["paths"]["5"]["supported"], direct["paths"]["5"]["predictions"],
              "closed", check["Production"]["closed"],
              "type", [q["closed_violations"] for q in check.values()],
              "silence", reach[reach["current"]]["false_silences"], flush=True)


def main(args):
    if not __debug__ or len(args) < 4:
        raise ValueError("Use TRACE_DIR POSITION_DIR MODE UID [MATRIX_FOLDER]")
    traces, positions, mode, uid, *other = args
    folder = other[0] if other else "matrix"
    if not folder.isidentifier():
        raise ValueError("Use a study directory name")
    arms = None if folder == "matrix" else MAIN[2:]
    output = trial(int(uid), mode, Path(traces), Path(positions), folder=folder, arms=arms)
    write(WORK / "scores" / folder / mode / f"{uid}.json", output)
    brief(output)


if __name__ == "__main__":
    main(sys.argv[1:])
