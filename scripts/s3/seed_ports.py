"""Post-solve audit of the source placement cap, independent of the local K sweep.

The frozen report stores the number of capacity exclusions, not their identities.
Recreate the proposal prefix only for capped or incomplete groups. Stop before
applying any atom, check the sealed proposals and release no new score. This
audit never sees dynamic labels or performs unbounded candidate enumeration.
"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import sys
import time
from unittest.mock import patch

from pythonstan.untrusted_llm.planned_seed import PlannedSeed
from scripts.s3.launch import prepared
from scripts.v31 import s3_solve
from scripts.v31.fp_domain import digest
from scripts.v31.fp_prepare import use
from scripts.v31.s3_design import hashes, manifest
from scripts.v31.s3_solve import filename


class AtProposalBoundary(Exception):
    """Purposefully interrupt only this read-only diagnostic interpreter."""


class Observe:
    def __init__(self, expected):
        self.expected = expected
        self.audit = {}
        self.sizes = {}
        self.original = PlannedSeed.propose_verified_seeds
        self.placement = PlannedSeed._place
        self.seen = False

    def place(self, eligible, aligned, symbols, intern, norm):
        seed = self.expected
        assert not self.seen
        result = self.placement(seed, eligible, aligned, symbols, intern, norm)
        self.seen = True
        for where, group in seed.plan.items():
            self.audit[where] = [int(stmt) for _, stmt in aligned[where]]
            self.sizes[where] = len(group)
        return result

    def propose(self, ports, symbols, intern, norm):
        self.original(self.expected, ports, symbols, intern, norm)
        assert self.seen
        raise AtProposalBoundary()


def observe(root, uid, arm, chosen):
    _, seed, _, _ = chosen
    assert type(seed) is PlannedSeed
    capture = Observe(seed)
    phases = []
    with patch.object(seed, "_place", capture.place), \
            patch.object(seed, "propose_verified_seeds", capture.propose), s3_solve.trace(phases):
        try:
            s3_solve.calculate(root, uid, arm, chosen)
        except AtProposalBoundary:
            return capture, phases
    raise AssertionError("Proposal boundary not visited")


def validate(raw, chosen):
    cfg, seed, _, meta = chosen
    assert cfg.max_refinement_queries == raw["k"] == seed.limit == 200
    for field in ("selection_sha256", "roles_sha256", "queries_sha256"):
        assert raw[field] == meta[field]
    for field, value in (("stats", seed.stats), ("rejected", seed.rejections),
                         ("received", seed.received), ("accepted", seed.decisions)):
        assert digest(value) == digest(raw[field]), field


def replay(base, raw):
    uid, mode, arm = (raw[k] for k in ("uid", "mode", "label"))
    root = s3_solve.inputs(base, uid, mode)
    assert s3_solve.digest(s3_solve.files(root)) == raw["source_sha256"]
    with patch.object(s3_solve, "get", prepared):
        chosen = s3_solve.config(base, uid, arm, root, mode)
    capture, phases = observe(root, uid, arm, chosen)
    validate(raw, chosen)
    checks = sum(p["property_candidates_attempted"] for p in phases)
    refusals = sum(p["property_candidates_refused"] for p in phases)
    costs = sum(p["contracts_cpu_ns"] for p in phases)
    data = [[where, capture.sizes[where], found] for where, found in sorted(capture.audit.items())]
    return dict(source_entries=data, phases=len(phases), candidates=checks,
                refused=refusals, contracts_ns=costs)


def identify(rows, limit):
    used = 0
    for point in rows:
        kind = reason(point, used, limit)
        point.update(earlier_atoms=used, route=kind)
        if kind == "placed":
            used += point["size"]
        assert used <= limit
        yield point


def reason(point, used, limit):
    if not point["size"]:
        return "empty"
    if point["source_veto"]:
        return "source_veto"
    if point["placed"]:
        assert point["size"] == point["placed"] and used + point["size"] <= limit
        return "placed"
    if not point["physical"]:
        return "no_ir"
    if point["eligible"] != 1:
        return "no_unique_open"
    if used + point["size"] > limit:
        return "cap"
    return "native_group"


def ticket_rows(raw, panel, extra):
    audit = {tuple(where): (n, found) for where, n, found in extra["source_entries"]}
    selection = {site: names for site, names, _ in raw["selection"]}
    veto = {tuple(at) for at, _ in raw["rejected"]}
    placed = Counter(v[2] for v in raw["accepted"] if v[-1] == "source")
    assert set(panel) == selection.keys()
    for key, info in sorted(panel.items(), key=lambda item: item[1]["span"]):
        where = tuple(info["span"])
        group = len(selection[key])
        count = sum(placed[num] for num in info["positions"])
        unique = len(audit[where][1]) if audit else None
        if audit:
            n, found = audit[where]
            assert n == (0 if where in veto else group)
            assert set(found) <= set(info["positions"])
            assert count == 0 or unique == 1
        yield dict(ticket=info["ticket"], size=group, physical=len(info["positions"]),
                   source_veto=where in veto, placed=count, eligible=unique)


def prove(rows, stats, replayed):
    counts = Counter(x["route"] for x in rows)
    assert stats["reviewed"] == len(rows) == len({x["ticket"] for x in rows})
    # The fallback also increments this counter once on stopping its route loop.
    fallback_stop = stats.get("cap_reached", 0) - counts["cap"]
    assert fallback_stop in (0, 1)
    if fallback_stop:
        assert stats["routed"] > 0 and stats["accepted source atoms"] < 200
        assert stats["accepted source atoms"] + stats.get("verified", 0) == 200
    assert stats.get("incomplete native group", 0) == counts["native_group"]
    assert stats.get("groups", 0) == counts["placed"]
    assert stats["accepted source atoms"] == sum(x["placed"] for x in rows)
    if replayed:
        assert stats.get("no unique open anchor", 0) == sum(x["eligible"] != 1 for x in rows)
    else:
        assert not (counts["cap"] or counts["native_group"])


def report(base, tag, uid, mode, label, k):
    assert label in ("P0", "L", "-O") and k == 200
    dest = filename(base, tag+"_ports", mode, uid, label, k)
    raw = json.loads(filename(base, tag, mode, uid, label, k).read_bytes())
    s3_solve.validate(raw)
    assert (uid, mode, label, k) == tuple(raw[key] for key in ("uid", "mode", "label", "k"))
    signed = digest(raw)
    if dest.is_file():
        assert json.loads(dest.read_bytes())["receipt"] == signed
        return
    panel = json.loads((base/"physical"/mode/f"{uid}.json").read_bytes())
    assert panel["source"] == raw["source_sha256"]
    stats = raw["stats"]
    needed = bool(stats.get("cap_reached") or stats.get("incomplete native group"))
    start, wall = time.process_time_ns(), time.perf_counter()
    extra = replay(base, raw) if needed else dict(source_entries=[], phases=0, candidates=0,
                                                       refused=0, contracts_ns=0)
    rows = list(identify(ticket_rows(raw, panel["records"], extra), 200))
    prove(rows, stats, needed)
    audit = digest(extra.pop("source_entries"))
    result = dict(uid=uid, mode=mode, label=label, k=k, receipt=signed, stats=stats, replayed=needed,
                  audit=audit, rows=rows, cpu_ns=time.process_time_ns()-start,
                  elapsed=round(time.perf_counter()-wall, 6), **extra)
    use(dest, result)
    print(uid, mode, label, Counter(r["route"] for r in rows), result["cpu_ns"]/1e9, flush=True)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 4:
        raise SystemExit("CPython 3.12 with assertions. Use STAGING TAG UID:MODE:ARM:200")
    folder, tag, item = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    assert hashes() == json.loads((folder / tag / "source.json").read_bytes())
    report(folder, tag, *manifest()[item])
