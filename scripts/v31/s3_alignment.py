"""Pre-inference rechecks of the real masked graph and every original micro seed reply."""
from __future__ import annotations

from collections import Counter
import json
import sys

from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.gates.physical_call_v31 import lexical_calls
from pythonstan.untrusted_llm.native_links_v31 import owners, ir_span
from pythonstan.untrusted_llm.response_display_v31 import exact_display
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro_plan import PUB, inputs, load, rid, units
from scripts.v31.fp_signature_replay import FILE
from scripts.v31.input_audit import files, require_tree
from scripts.v31.native import write


def physical(uid):
    src = MASK / str(uid)
    require_tree(uid, src)
    choices = json.loads((WORK / "nomination78/full/L" / f"{uid}.json").read_bytes())
    assert choices["source"] == digest(files(src))
    old = {tuple(x["key"]) for x in choices["rows"]}
    recorder = core.tm.InMemoryTelemetryRecorder
    project, *_ = core._frontend(str(src.resolve()), core._Telemetry(recorder(), recorder()))
    index = project.sym_index
    units_ = {sid: index.get_scope_unit(sid) for sid in index.scope_ids_in_project()}
    sites = {st.stmt_id: ir_span(host.qualname, st)
             for host, _, st in lexical_calls(units_)}
    located = owners(index, sites)
    rows = {}
    for k, _ in choices["offers"]:
        key = tuple(k)
        matches = located[key]
        assert all(sites[st] == key for _, st in matches)
        rows[digest(k)] = dict(source=k, previous=key in old, matches=matches)
    return dict(rows=rows, source=choices["source"], uid=uid)


def replies():
    plan, raw = inputs()
    votes = load()
    amendments = json.loads(FILE.read_text())
    rows = []
    for case, d in units():
        for r in plan["projects"][case]["rows"]:
            if "site" not in r:
                continue
            key = r["request"]
            item = d.open[r["site"]]
            job = d.opening(item)
            assert rid(job) == key
            text = job["messages"][1]["content"]
            options = json.loads(text.split("\nCurrent task\n")[-1])["options"]
            env, n = exact_display(raw[key], options)
            before = votes[key]
            assert not before.get("follow")
            after = amendments.get(case, {}).get(key, before)
            names, why = d.decide(item, env)
            assert list(names) == after["targets"] and why == after["reason"], (case, n, why)
            assert bool(n) == (key in amendments.get(case, {})), case
            rows.append(dict(case=case, id=key, normalized=n, reason=why, targets=digest(list(names))))
    return rows


def verify(data):
    p = data["physical"]
    items = list(p["rows"].values())
    matched = [item for item in items if len(item["matches"]) == 1]
    legacy = [item for item in items if item["previous"]]
    assert len(legacy) == 99 and len(items) == 103
    for r in legacy:
        assert r in matched
    assert len({x["matches"][0][1] for x in matched}) == len(matched)
    for r in matched:
        if not r["previous"]:
            assert r["source"][0] + "." in r["matches"][0][0]
    print("Sites", len(items), "original", len(legacy), "now", len(matched))
    assert len(matched) == len(items)
    check_decoder(data)


def check_decoder(data):
    old = json.loads(FILE.read_bytes())
    saved = load()
    for row in data["decoder"]:
        x = old.get(row["case"], {}).get(row["id"], saved[row["id"]])
        assert x["reason"] == row["reason"] and digest(x["targets"]) == row["targets"]
    assert len({d["id"] for d in data["decoder"]}) == len(data["decoder"])
    print("Selections", len(data["decoder"]), Counter(r["normalized"] for r in data["decoder"]))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise RuntimeError("Use --build to run the preflight.")
    path = PUB / "scale3_alignment.json"
    if sys.argv[1:]:
        write(path, dict(physical=physical(17), decoder=replies()))
    verify(json.loads(path.read_bytes()))
