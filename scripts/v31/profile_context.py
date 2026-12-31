"""Capture caller context for residuals separately from the unmodified CPython runs."""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from unittest.mock import patch

from benchmark.pydysem import evaluate_pydysem as dyn
from scripts.v31.profile_snapshot import digest, row

CONTEXT = """
visits = []
last_fields = []
def field_snapshot(frame, site):
    if frame.f_code.co_name != "__new__":
        return
    local = frame.f_locals
    namespace = local.get("ns")
    if type(namespace) is dict and namespace and "v" in local:
        key = tuple(namespace)[-1]
        if type(key) is str:
            last_fields.append((site[1], key, local["v"] is namespace[key],
                                "k" in local, local.get("k",key) == key, type_label(local["v"])))

def capture(frame, csite, site):
    step = frame.f_back
    between = []
    for _ in range(12):
        if step is None:
            return
        if frame_site(step) == csite:
            caller = os.path.relpath(csite[0],root)
            target = os.path.relpath(site[0],root)
            visits.append((caller,csite[1],step.f_lineno,target,site[1],
                           frame.f_code.co_firstlineno,frame.f_lineno,between))
            return
        between.append(step.f_code.co_qualname)
        step = step.f_back

"""


def instrumented(script):
    definition = "def profiler(frame, event, arg):"
    edge = "edges.add((*csite, *site))"
    result = '"types": sorted(var_types)'
    assert all(script.count(s) == 1 for s in (definition, edge, result))
    script = script.replace(definition, CONTEXT + definition)
    script = script.replace(edge, edge + "\n            capture(frame,csite,site)")
    ret = 'elif event == "return" and not is_mod:'
    assert script.count(ret) == 1
    script = script.replace(ret, ret + "\n        field_snapshot(frame,site)")
    return script.replace(result, result + ', "visits": visits, "last_fields": last_fields')


def context(case, prior):
    examples = []
    fields = []
    types = {}
    original = dyn._ingest_trace_payload

    def record(root, table, payload, edges, observed):
        original(root, table, payload, edges, observed)
        examples.extend(payload["visits"])
        types.update(observed)
        fields.extend(payload["last_fields"])

    with (
        patch.object(dyn, "_PROFILE_RUNNER", instrumented(dyn._PROFILE_RUNNER)),
        patch.object(dyn, "_ingest_trace_payload", record),
    ):
        result = row(case)
    assert digest(result) == digest(prior)
    coordinates = sorted((*k, sorted(v)) for k, v in types.items())
    assert digest(coordinates) == prior["types"]
    return dict(visits=examples, types=coordinates, last_fields=fields)


def focus(left, right, previous):
    delta = {name for name, item in left.items() if item["types"] != right[name]["types"]}
    for name, item in previous.items():
        static = item["arms"]["connected"]
        if static["missing"] or static["extra"]:
            delta.add(name)
    return delta


def run(directory, results):
    files = sorted((directory / "one").glob("cpython-*.json"))
    assert len(files) == 2
    a, b = (json.loads(q.read_text())["observations"] for q in files)
    prior = json.loads(results.read_text())["results"]
    selected = focus(a, b, prior)
    version = platform.python_version()
    name = f"cpython-{version}.json"
    controls = json.loads((directory / "one" / name).read_text())["observations"]
    path = directory / "detail" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    for case in dyn.discover_pydysem_cases():
        if case.case_id in selected:
            data[case.case_id] = context(case, controls[case.case_id])
            print(version, case.case_id, flush=True)
    assert set(data) == selected
    with path.open("x") as stream:
        json.dump(data, stream, sort_keys=True, separators=(",", ":"), allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    if len(sys.argv) != 3 or not __debug__ or sys.argv[1] != "record":
        raise SystemExit("Use record and a folder with both unmodified runtime measurements")
    run(Path(sys.argv[2]), Path("artifacts/v31/public/descriptor_entry.json"))
