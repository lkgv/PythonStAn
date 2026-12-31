"""Independent map of masked expression spans to physical statements before scoring."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys

from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.gates.physical_call_v31 import lexical_calls
from pythonstan.untrusted_llm.native_links_v31 import full_span, ir_span, owners
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.input_audit import files
from scripts.v31.native import canonical
from scripts.v31.s3_directory import get
from scripts.v31.s3_panel import inputs


def bindings(root):
    recorder = core.tm.InMemoryTelemetryRecorder
    project, *_ = core._frontend(str(root.resolve()), core._Telemetry(recorder(), recorder()))
    index = project.sym_index
    units = {sid: index.get_scope_unit(sid) for sid in index.scope_ids_in_project()}
    physical, children = {}, {}
    for host, scope, call in lexical_calls(units):
        key = call.stmt_id
        assert key not in physical
        physical[key] = ir_span(host.qualname, call)
        if host is not scope:
            assert scope.is_comprehension and host.file_path == scope.file_path
            assert host.module_qualname == scope.module_qualname
            children[str(key)] = (canonical(scope.qualname), *physical[key])
    lookup = owners(index, physical)
    for k, pairs in lookup.items():
        assert all(physical[sid] == k for _, sid in pairs)
    return physical, children, lookup


def inventory(directory, src):
    physical, children, lookup = bindings(src)
    cases = {}
    for ticket, t in directory.open.items():
        item = t.site
        key = item.site
        assert sha256(key.encode()).hexdigest()[:14] == ticket
        point = full_span(canonical(item.host.name), item.node)
        positions = [sid for _, sid in lookup.get(point, ())]
        cases[key] = dict(ticket=ticket, span=point, kind=item.kind, positions=positions,
                          child=sorted(s for s in positions if str(s) in children),
                          choices=t.choices, extras=t.extras,
                          static=directory.static[ticket]["selected"], weights=t.weights)
    assert len(cases) == len(directory.open)
    return dict(records=cases, children=children, physical=len(physical), source=digest(files(src)))


def summarize(data):
    records = data["records"].values()
    complete = Counter(len(v["positions"]) for v in records)
    return dict(offers=len(records), unique=complete[1], absent=complete[0],
                multiple=len(records)-complete[1]-complete[0],
                synthetic=sum(bool(v["child"]) for v in records),
                total_calls=data["physical"], child_calls=len(data["children"]))


def prepare(base, uid):
    directory = get(base, uid)
    for mode in ("full", "library"):
        dest = base / "physical" / mode / f"{uid}.json"
        root = inputs(base, uid, mode)
        if dest.is_file():
            data = json.loads(dest.read_bytes())
            assert digest(files(root)) == data["source"]
        else:
            data = inventory(directory, root)
            use(dest, data)
        print(uid, mode, summarize(data), flush=True)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) < 3:
        raise SystemExit("Use STAGING UID ...")
    for uid in map(int, sys.argv[2:]):
        prepare(Path(sys.argv[1]), uid)
