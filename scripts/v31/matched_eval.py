"""Repeat the locked native study on an independently staged, masked source checkout.

The solver receives only public, label-free inputs. All trace access follows a complete
publication, including entry specialization. Both executions are kept on any mismatch.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.matched import ARMS, DEST, calculate, check, digests, prepare, show
from scripts.v31.native import (
    DEV,
    NAMES,
    audit,
    canonical,
    graph_rows,
    truth_for,
    write,
)
from scripts.v31.native_report import DATA, fingerprint
from scripts.v31.profile import metrics
from scripts.v31.reach import audited

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.three_valued_reachability_client import (
    discover_unified_entry_roots,
)
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient

TREATMENT = "matched"
DIRECTORY = DATA / TREATMENT


def _verified_publication(out, raw):
    edges = CallGraphClient().extract_call_graph(out, current=True)
    records = TypeInferenceClient().extract_project_types(out, current=True)
    assert fingerprint(graph_rows(edges)) == fingerprint(raw["edges"])
    mapped = sorted(
        (r.module, r.lexical_scope, r.var_location, r.inferred_types, r.has_open_boundary)
        for r in records
    )
    assert fingerprint(mapped) == fingerprint(raw["types"])
    return edges, records


def evaluate(uid, raw, out):
    check(raw)
    edges, records = _verified_publication(out, raw)
    roots = discover_unified_entry_roots(out)
    obs, truth = truth_for(uid)
    audit(raw, out, edges, records, truth, NAMES[uid], None, None, None)
    raw["r10"] = audited(out, edges, roots, {q for edge in obs for q in edge})
    raw["metrics"] = {
        view: metrics(raw, obs, view == "Production", sorted(map(canonical, roots)))
        for view in ("Production", "All")
    }
    return raw


def compare(left, right):
    before, after = digests(left), digests(right)
    for label in ("activation", "seeds", "policy_calls", "changed_role_calls", "design"):
        before[label] = fingerprint(left[label])
        after[label] = fingerprint(right[label])
    for field in ("visited", "deferred", "scheduled", "deferred_stmt"):
        before[field] = fingerprint((left["local_budget"] or {}).get(field))
        after[field] = fingerprint((right["local_budget"] or {}).get(field))
    return sorted(k for k in before if before[k] != after[k])


def check_replication(raw):
    blinded = DEST / raw["arm"] / f"{raw['uid']}.json"
    if not blinded.exists():
        return "pending"
    diff = compare(json.loads(blinded.read_text()), raw)
    return "drift-" + ",".join(diff) if diff else "matched"


def group(root, uid, arms):
    if uid not in DEV or set(arms) - set(ARMS):
        raise ValueError("unknown project or treatment")
    plan = prepare(uid, root)
    for arm in arms:
        path = DIRECTORY / arm / f"{uid}.json"
        if not path.exists():
            raw, out = calculate(uid, root, arm, plan)
            evaluate(uid, raw, out)
            write(path, raw)
            del out
        record = json.loads(path.read_text())
        check(record)
        show(record)
        inc = record["inclusion"]
        print(
            "replication",
            uid,
            arm,
            check_replication(record),
            record["metrics"]["Production"]["hits"],
            record["metrics"]["All"]["hits"],
            "alerts",
            len(record["r10"]["after"]["false_silences"]),
            inc["normal_exit_dead_violations"],
            inc["certified_closed_violations"],
            flush=True,
        )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions to rerun the matched study")
    base = Path(sys.argv[1])
    for u in map(int, sys.argv[3:]):
        group(base / str(u), u, sys.argv[2].split(","))
