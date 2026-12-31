"""Replay the static tie control, the retained first-rank comparator and DeepSeek."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.inheritance_checks import tables
from scripts.v31.inheritance_metrics import record
from scripts.v31.inheritance_panel import changes, compare_inputs, scores, stress
from scripts.v31.inheritance_votes import record_all
from scripts.v31.native_report import PUB
from scripts.v31.order_report import verify_file
from scripts.v31.replay_receiver import receipts
from scripts.v31.trial_tables import store


def read(kind):
    return json.loads((PUB / ("inheritance_" + kind + ".json")).read_text())


def rebuild(folder, caps):
    inputs = read("inputs")
    choices = json.loads((folder / "answers.json").read_text())
    assert list(compare_inputs(inputs, choices))
    assert len(choices) == 6
    states = list(record(folder, caps))
    tables(states, choices)
    store("inheritance_choices", choices)
    store("inheritance_native", states)


def check_publications(native, source):
    root = source / "solves"
    for data in native:
        uid = data["uid"]
        (state,) = [v for v in data["runs"] if v["arm"] == "inheritance"]
        path = root / f"{uid}.json"
        if state["reuse"]:
            assert not path.exists()
            continue
        raw = json.loads(path.read_text())
        assert raw["uid"] == uid and raw["arm"] == "inheritance"
        assert raw["settled"] and not raw["exhausted"]
        assert receipts(raw) == state["receipt"]
        print(uid, "solver publication reproduced")


def replay(write=False, source=None, solves=None):
    inputs, choices, native = map(read, ("inputs", "choices", "native"))
    if source:
        assert record_all(source, inputs) == choices
    if solves:
        check_publications(native, solves)
    rows = list(compare_inputs(inputs, choices))
    results = tables(native, choices)
    results.update(
        panel=list(scores(rows)), changed=list(changes(rows)), locales=list(stress(rows))
    )
    for name, values in results.items():
        verify_file(PUB / ("inheritance_" + name + ".csv"), values, write)
    for r in results["panel"]:
        if (r["subset"], r["left"], r["right"]) == ("multi", "model", "inheritance") and r[
            "section"
        ] in ("Dev-6", "outside_Arrow"):
            print(r["section"], r["evidence"], r["left_hits"], "vs", r["right_hits"], "of", r["n"])
    for r in results["direct"]:
        if r["view"] == "Production" and r["project"] == "Dev-6":
            print(r["arm"], r["hits"], "hits", r["exports"], "exports", r["exact_hits"], "exact")


def main(args):
    if not __debug__:
        raise SystemExit("Use Python assertions")
    if not args:
        replay()
    elif args == ["write"]:
        replay(True)
    elif len(args) == 3 and args[0] == "record":
        rebuild(Path(args[1]), Path(args[2]))
        replay(True)
    elif len(args) == 2 and args[0] == "--source":
        replay(source=Path(args[1]))
    elif len(args) == 2 and args[0] == "--solves":
        replay(solves=Path(args[1]))
    else:
        raise SystemExit(
            "No arguments for offline replay, --source masked-root for source reranking, --solves root for new solves"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
