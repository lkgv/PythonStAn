"""Replay accepted input alternatives and caller dependencies from non-executable evidence."""

from __future__ import annotations

import json

from scripts.v31.isolated_source import MANIFEST, include
from scripts.v31.native import NAMES
from scripts.v31.native_report import fingerprint
from scripts.v31.replay_micro import read
from scripts.v31.replay_tuple import PLAN, STEM, prepare
from scripts.v31.sentinel_jobs import cells

from pythonstan.clients_and_eval.fallback_paths_v31 import Step

STAGES = tuple(step.value for step in Step)


def span(s):
    a, b, c, d = s
    assert all(type(n) is int for n in s) and a >= 1 and min(b, d) >= 0 and (a, b) < (c, d)
    return a


def length(info):
    return max([r[0] for r in info["rejected"]] + [0]) + int(bool(info["kept"]))


def replay_chain(info, steps):
    kept = info["kept"]
    rejected = info["rejected"]
    assert set(kept) | {r[1] for r in rejected} == set(steps)
    assert len(steps) == len(kept) + len(rejected)
    assert kept == list(STAGES[: len(kept)])
    active = list(steps)
    assert info["rounds"] == length(info)
    for i in range(1, info["rounds"] + 1):
        removed = [r for r in rejected if r[0] == i]
        assert removed or i == info["rounds"]
        for _, k, reason in removed:
            assert k in active and reason in ("missing dependency", "body or premise refused")
            parent = STAGES.index(k) - 1
            absent = parent >= 0 and STAGES[parent] not in active
            assert absent == (reason == "missing dependency")
        active = [s for s in active if s not in {r[1] for r in removed}]
    assert active == kept


def check_position(when, u, item):
    proof = item["proof"]
    replay_chain(proof, STAGES)
    kept = proof["kept"]
    assert kept and kept[0] == "returns"
    e = item["origin"]
    assert (e is not None) == ("origin" in kept)
    if e is None:
        assert not item["ablate"]
        return
    assert e["selected"].isidentifier() and e["sentinel"].isidentifier()
    assert e["selected"] != e["sentinel"] and e["calls"]
    assert all(span(v) > 0 for v in e["calls"])
    assert e["omitted"] == [k for k in when if k in e["omitted"]]
    assert span(e["argument"]) <= span(e["created"]) <= span(u["call"])
    assert span(u["call"]) <= span(e["guard"]) <= span(e["test"]) <= span(e["result"])
    assert len(item["ablate"]) == 3
    for i, info in enumerate(item["ablate"]):
        replay_chain(info, STAGES[:i] + STAGES[i + 1 :])
        assert info["kept"] == list(STAGES[:i]) and info["rounds"] == 3 - i + int(i > 0)
        assert all(r[2] == "missing dependency" for r in info["rejected"])


def uses(manifest, meta, q, width, record):
    seen = set()
    for u in record["uses"]:
        body = u["body"]
        key = u["path"], tuple(u["call"])
        assert key not in seen
        seen.add(key)
        assert manifest[str(meta["uid"])]["files"][u["path"]] == body["source"]
        assert include(u["path"]) == u["production"]
        assert 1 <= body["line"] <= span(u["call"])
        assert [i["index"] for i in u["positions"]] == list(range(width))
        for item in u["positions"]:
            check_position(q["when"], u, item)
            e = item["origin"] or {}
            kept = item["proof"]["kept"]
            yield dict(
                consumer=body["name"],
                path=u["path"],
                line=u["call"][0],
                column=u["call"][1],
                production=int(u["production"] and meta["production"]),
                position=item["index"],
                unpack=int("unpack" in kept),
                excluded=int("exclude" in kept),
                origin=int("origin" in kept),
                value=e.get("selected", ""),
                sentinel=e.get("sentinel", ""),
                calls=" ".join(str(x[0]) for x in e.get("calls", [])),
                omitted=" ".join(k for k, _ in e.get("omitted", [])),
                ablations=len(item["ablate"]),
            )


def verify_panel(meta, table, row):
    choices = row["choices"]
    assert len(set(map(tuple, choices))) == len(choices)
    for name, width in choices:
        assert name in meta["parameters"] and type(width) is int and 1 <= width <= 32
    order = [(meta["parameters"].index(k), w) for k, w in choices]
    assert order == sorted(order)
    expected = [k for k, z in table.items() if z["refusal"]]
    assert expected == [tuple(map(tuple, q["when"])) for q in row["refusals"]]
    verify_choices(choices, row)


def verify_choices(choices, row):
    for q in row["refusals"]:
        indices = [z["choice"] for z in q["passed"]]
        assert indices == sorted(set(indices))
        for z in q["passed"]:
            assert type(z["choice"]) is int and 0 <= z["choice"] < len(choices)
            assert z["input_exits"] and z["displays"] and len(bytes.fromhex(z["proof"])) == 32
            exits = z["input_exits"] + z["displays"]
            assert len(exits) == len(set(map(tuple, exits))) and all(span(s) > 0 for s in exits)


def summarize(meta, row):
    project = NAMES[meta["uid"]]
    group = row["refusals"]
    good = [p for q in group for p in q["passed"]]
    return dict(
        project=project,
        production=int(meta["production"]),
        label=meta["label"],
        producer=meta["body"]["name"],
        refusals=len(group),
        options=len(row["choices"]),
        attempts=len(group) * len(row["choices"]),
        cheap_proved=sum(p["choice"] == 0 for p in good),
        exhaustive_proved=len(good),
        linked_calls=sum(len(p["uses"]) for p in good),
    )


def static(data):
    fixed = read(STEM)
    schedule = read(PLAN)
    manifest = json.loads(MANIFEST.read_text())
    assert data["inventory"] == fingerprint(schedule) and data["fixed"] == fingerprint(fixed)
    assert set(data["records"]) == {m["label"] for m in schedule["inventory"]}
    jobs = {(r["subject"], tuple(map(tuple, r["when"]))): r for r in cells()}
    inventory = []
    proofs = []
    links = []
    for meta, table, _ in prepare(schedule, fixed):
        label = meta["label"]
        row = data["records"][label]
        verify_panel(meta, table, row)
        inventory.append(summarize(meta, row))
        for q in row["refusals"]:
            guard = tuple(map(tuple, q["when"]))
            job = jobs.get((label, guard))
            for p in q["passed"]:
                name, width = row["choices"][p["choice"]]
                fields = dict(
                    project=NAMES[meta["uid"]],
                    producer=meta["body"]["name"],
                    label=label,
                    flags=" ".join(f"{k}={v}" for k, v in guard),
                    depth=len(guard),
                    formal=name,
                    width=width,
                    cheap=int(p["choice"] == 0),
                    scheduled=int(bool(job)),
                )
                proofs.append(
                    dict(
                        **fields,
                        production=int(meta["production"]),
                        inputs=len(p["input_exits"]),
                        displays=len(p["displays"]),
                        links=len(p["uses"]),
                    )
                )
                links.extend(dict(**fields, **x) for x in uses(manifest, meta, q, width, p))
    return inventory, proofs, links
