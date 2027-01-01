"""Relate actual property requests to signed IR hosts and native admission logs.

Each snapshot is taken just after a pass. It cannot identify a branch at a
specific earlier visit. Omit source text and raw target names from the join.
"""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import sys

from scripts.s3 import claim_evidence as ev, claim_summary, locations
from scripts.s3 import study_plan, study_results
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.native import canonical, ROOT
from scripts.v31.native_report import PUB
from scripts.v31.s3_freeze import MANIFEST
from scripts.v31.s3_results import compact
from scripts.v31.s3_solve import filename
from scripts.v31.s3_tables import emit, read, collect


def project_host(host):
    name = canonical(host["scope"])
    sites = [[digest((name, *map(int, sub.split(".")))), stmt, compiler]
             for sub, stmt, compiler in host["sites"]]
    return dict(host, scope=digest(name), sites=sites)


def sample(base, tag, before, arm, requests):
    uid, mode = arm["uid"], arm["mode"]
    file = filename(base, tag, mode, uid, "L", 200)
    raw = read(file)
    assert digest(raw) == arm["receipt"]
    point = read(base / (tag + "_eligibility") / f"{uid}_{mode}_L_200.json")
    assert point["cell"] == f"{uid}:{mode}:L:200"
    assert point["file"] == sha256(file.read_bytes()).hexdigest()
    assert digest(raw["queries"]) == arm["signatures"]["queries_plan"]
    assert [q for q in raw["queries"] if q[1] == ev.KIND] == [q for _, _, q in requests.values() if q]
    physical = read(base / f"physical/{mode}/{uid}.json")
    assert raw["source_sha256"] == physical["source"]
    direct, child = ev.statements(raw, physical)
    names = {}
    for k, (span, winners, _) in requests.items():
        item = before["rows"][k]
        assert item["span"] == digest(span) and item["members"] == ev.opaque(k, winners)
        assert item["sites"] == sorted(direct[span]) and item["children"] == sorted(child[span])
        if winners:
            names[k] = digest(span[0])
    stages = [dict(scopes=[project_host(r) for r in v["scopes"]], read_cpu_ns=v["read_cpu_ns"])
              for v in point["stages"]]
    return dict(stages=stages, names=names, file=point["file"], capture=digest(point))


def source_index(signed):
    items = defaultdict(list)
    src = read(MANIFEST)
    for name in sorted(src.keys() | signed["edits"].keys()):
        if not name.startswith("pythonstan/tcb_core/gates/"):
            continue
        old = (ROOT / name).read_text() if name in src else ""
        delta = signed["edits"].get(name)
        text = study_plan.restore(old, delta["edits"]) if delta else old
        assert sha256(text.encode()).hexdigest() == (delta["after"] if delta else src[name])
        for fn in ast.walk(ast.parse(text)):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for line in range(fn.lineno, fn.end_lineno + 1):
                    items[f"{fn.name}@{line}"].append(name)
    return items


def frame(scope):
    if not scope["signed"]:
        return "unsigned"
    if not scope["sync"]:
        return "non_sync"
    if not scope["framed"]:
        return "unframed"
    if scope["clean"] and scope["speculative"]:
        return "mixed"
    if scope["clean"]:
        return "clean_only"
    if scope["speculative"]:
        return "supported_peer" if scope["supported"] else "unsupported_peer"
    return "dormant"


def state(stage, host, item):
    if not item["sites"]:
        return "no_direct_site"
    matches = [(r, c) for r in stage["scopes"] if r["scope"] == host
               for h, s, c in r["sites"] if h == item["span"] and s in item["sites"]]
    if not matches:
        return "host_or_span_missing"
    values = {"compiler" if flag else frame(scope) for scope, flag in matches}
    return next(iter(values)) if len(values) == 1 else "several_states"


def layer(c):
    if c["verified"]:
        return "verified"
    return "refused" if c["refused"] else "unvisited"


def details(point, anchor, before, arm):
    active = point["names"]
    assert set(active) == {k for k, el in before["rows"].items() if el["members"]}
    assert len(active) == arm["execution"]["queries"].get(ev.KIND, 0)
    visits, previous = ev.directed(arm), ev.directed(anchor)
    linked = ev.supports(arm)
    stages = point["stages"]
    assert stages and all(stage["read_cpu_ns"] > 0 for stage in stages)
    for k, host in sorted(active.items()):
        r = before["rows"][k]
        ids = r["sites"]
        now = sum((visits[i] for i in ids), Counter())
        prior = sum((previous[i] for i in ids), Counter())
        kept = set(ev.opaque(k, (q for i in ids for q in linked[i])))
        nominees, seen = set(r["members"]), set(r["seen"])
        phases = [state(s, host, r) for s in stages]
        reasons = [[status, why, n] for i, status, why, n in arm["execution"]["directions"] if i in ids]
        yield dict(uid=arm["uid"], mode=arm["mode"], request=k, physical=len(ids),
                   observed=int(bool(seen)), matched=int(bool(seen & nominees)),
                   previous=layer(prior), result=layer(now), visits=sum(now.values()),
                   verified=now["verified"], matched_live=int(bool(kept & nominees & seen)),
                   first=phases[0], last=phases[-1], changed=int(len(set(phases)) > 1),
                   states=compact(phases), reasons=compact(reasons))


def timing(point, arm):
    snaps = point["stages"]
    ns = sum(s["read_cpu_ns"] for s in snaps)
    assert 0 < ns / 1e9 < arm["measures"]["solver"]
    return dict(uid=arm["uid"], mode=arm["mode"], stages=len(snaps), read_cpu_ns=ns,
                solver_cpu_s=arm["measures"]["solver"], capture=point["capture"], file=point["file"])


def assemble(base, tag, groups, before, inputs):
    out = {}
    for uid, spec in inputs.items():
        requests = ev.proposals(base, uid, spec)
        for mode in ("full", "library"):
            cell = f"{uid}:{mode}:L:200"
            out[cell] = sample(base, tag, before[cell], groups[cell], requests)
    return out


def release(tag, base):
    signed = study_plan.check(tag)
    materialize(tag, base, signed, study_results.collect(tag))


def materialize(tag, base, signed, groups):
    inputs = ev.inputs()
    by_site = {f'{r["uid"]}:{r["mode"]}:L:200': r for r in read(ev.EVIDENCE)}
    prior, current = map(study_results.cells, (collect(), groups))
    dest = PUB / f"scale3_{tag}_hosts.json"
    if base:
        use(dest, assemble(base, tag, current, by_site, inputs))
    hosts = read(dest)
    assert len(hosts) == len(by_site) == 18 and hosts.keys() == by_site.keys()
    table, cases = [], []
    meters = read(PUB / f"scale3_{tag}_clocks.json")
    for cell, proposal in by_site.items():
        a, b = prior[cell], current[cell]
        assert proposal["receipt"] == a["receipt"] and hosts[cell]["file"] == meters[cell]["file_sha256"]
        study_results.matched(a, b)
        for view in a["views"]:
            assert a["views"][view]["sites"]["layout"] == b["views"][view]["sites"]["layout"]
        # Binding to b was checked against its actual offers, sites and query order in sample().
        table.append(claim_summary.rollup(dict(proposal, receipt=b["receipt"]), b, inputs[b["uid"]][2]))
        cases.extend(details(hosts[cell], a, proposal, b))
    assert len(cases) == sum(r["nominated"] for r in table)
    assert sum(x["matched_live"] for x in cases) == sum(r["matched_published"] for r in table)
    emit(tag + "_hosts", cases, bool(base))
    emit(tag + "_host_cpu", (timing(hosts[k], current[k]) for k in by_site), bool(base))
    emit(tag + "_nomination_checks", table, bool(base))
    emit(tag + "_gate_locations", locations.full_index(groups, source_index(signed)), bool(base))
    emit(tag + "_nomination_verdicts", claim_summary.visits(groups, by_site.values()), bool(base))


if __name__ == "__main__":
    args = sys.argv[1:]
    if not __debug__ or len(args) not in (1, 3):
        raise SystemExit("Use [--build STAGING] STUDY")
    assert len(args) == 1 or args[0] == "--build"
    release(args[-1], None if len(args) == 1 else Path(args[1]))
