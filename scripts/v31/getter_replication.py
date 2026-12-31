"""Compare the typed read-only client to H, S2 and O2 records on six projects."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

from scripts.v31.anchor_trial import signature
from scripts.v31.isolate_trial import execute
from scripts.v31.isolated_source import verify
from scripts.v31.matched_eval import _verified_publication
from scripts.v31.native import DEV, NAMES, canonical, graph_rows, write
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.property_measure import BASE, RULES, extend, root_name, select
from scripts.v31.replay_receiver import receipts
from scripts.v31.trial_tables import store

from pythonstan.clients_and_eval.conditional_getters_v31 import conditional_getters

STEM = "getter_replication"


def line_set(rows):
    return {(canonical(x[0]), canonical(x[1]), x[2], x[3]) for x in rows}


def project(raw, out, item, policy):
    result = conditional_getters(out, public_only=policy == "public")
    rows = [asdict(x) for x in result.reads]
    assert rows == select(item, policy)
    assert graph_rows(result.original) == raw["edges"]
    assert all(e.provenance == "HeuristicSeed" for e in result.added)
    assert result.original.isdisjoint(result.added)
    before = line_set(raw["edges"])
    additions = line_set(graph_rows(result.added))
    assert before.isdisjoint(additions)
    assert len(additions) == len(result.added)
    after = extend(raw, rows)
    expected = line_set(after["edges"])
    assert before | additions == expected == line_set(graph_rows(result.edges))
    return dict(
        projections=fingerprint(rows),
        edge_hash=fingerprint(after["edges"]),
        additions=len(additions),
        extra=fingerprint(sorted(additions)),
    )


def repeat(folder, uid, item):
    source = folder / "isolated" / str(uid) / "source"
    _, inventory = verify(source, uid)
    spec = folder / "complete" / "treatments" / str(uid) / "conditions.json"
    table = json.loads(spec.read_text())["choices"]
    assert inventory["source"] == table["source"] and uid == table["uid"]
    raw, out = execute(source, table, item["arm"])
    pub = out.pt_solver.settled_publication()
    assert pub is not None and signature(raw) == item["signature"]
    result = {p: project(raw, out, item, p) for p in RULES}
    _verified_publication(out, raw)
    assert out.pt_solver.settled_publication() is pub
    return dict(
        uid=uid,
        arm=item["arm"],
        proof=signature(raw),
        treatment=raw["treatment"],
        emissions=receipts(raw),
        results=result,
    )


def verify_result(uid, row, prior):
    item = prior["item"]
    assert (row["uid"], row["arm"]) == (uid, item["arm"])
    assert row["proof"] == item["signature"] and row["treatment"] == item["treatment"]
    assert row["emissions"] == item["emissions"] and set(row["results"]) == set(RULES)
    preexisting = {r["stmt"] for r in prior["witnesses"] if r["native_site"]}
    for policy, event in row["results"].items():
        scope = select(item, policy)
        assert event["projections"] == fingerprint(scope)
        assert event["edge_hash"] == prior["policies"][policy]["edge_hash"]
        additions = sorted(
            {
                (canonical(r["caller"]), canonical(r["callee"]), r["line"], "HeuristicSeed")
                for r in scope
                if r["stmt"] not in preexisting
            }
        )
        assert (event["additions"], event["extra"]) == (len(additions), fingerprint(additions))


def trials(directory, uid, arm, baseline, gather):
    path = directory / "getter-release" / arm / f"{uid}.json"
    if not gather:
        if path.exists():
            raise FileExistsError(path)
        output = repeat(directory, uid, baseline["item"])
        verify_result(uid, output, baseline)
        write(path, output)
    return json.loads(path.read_text())


def run(directory=None, selected=DEV, *, gather=False):
    original = json.loads((PUB / "getter_view.json").read_text())
    data = {} if directory else json.loads((PUB / (STEM + ".json")).read_text())
    for uid in selected:
        for arm in BASE:
            prior = original[str(uid)]["cells"][root_name(uid, arm)]
            key = f"{uid}.{arm}"
            assert prior["item"]["arm"] == arm
            if directory:
                data[key] = trials(directory, uid, arm, prior, gather)
            verify_result(uid, data[key], prior)
            counts = [data[key]["results"][p]["additions"] for p in RULES]
            print(NAMES[uid], arm, "getter additions", *counts, flush=True)
    if gather or directory is None:
        assert set(data) == {f"{u}.{a}" for u in DEV for a in BASE}
    if gather:
        store(STEM, data)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use assertions")
    if not sys.argv[1:]:
        run()
    elif sys.argv[1] == "record" and len(sys.argv) == 3:
        run(Path(sys.argv[2]), gather=True)
    elif sys.argv[1] == "repeat" and len(sys.argv) >= 4:
        run(Path(sys.argv[2]), list(map(int, sys.argv[3:])))
    else:
        raise SystemExit("Use no argument, record folder, or repeat folder project_ids")
