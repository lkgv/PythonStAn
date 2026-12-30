"""Source-only Dev-6 controls with a common admissions cap and a full local queue.

The public inputs contain source digests and action choices only. No observed edges
or trace data are used even when running from a checkout with private evaluation data.
"""

from __future__ import annotations

import json
import sys
from hashlib import sha256
from time import process_time_ns

from scripts.v3.arms import configuration
from scripts.v31.deadlines import counters
from scripts.v31.entry_metrics import summarize
from scripts.v31.native import ART, DEV, NAMES, is_test, mask, solve, write
from scripts.v31.native_arms import RolePolicy
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.provider import MODEL, canonical
from scripts.v31.receiver_trials import evidence
from scripts.v31.replay_receiver import DECISIONS, build

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.policy_v3 import Role
from pythonstan.untrusted_llm.routed_seed import RoutedSeed
from pythonstan.untrusted_llm.schedule_v3 import role_jobs, tickets

ARMS = ("B", "U", "H", "A", "S2", "AS2", "O2", "AO2")
SOURCES = ("S2", "AS2", "O2", "AO2")
OVERRIDES = ("A", "AS2", "AO2")
LIMIT = 200
GUARD_MS = 3_600_000
RECEIPTS = PUB / "role_choices.json"
SPEC = PUB / "matched_design.json"
DEST = ART / "stage3" / "blinded"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def design():
    return dict(
        arms=ARMS,
        method_binding=SOURCES,
        role_overrides=OVERRIDES,
        guard_ms=GUARD_MS,
        queue_limit=LIMIT,
        proposal_limit=LIMIT,
        inputs={p.name: digest(p) for p in (RECEIPTS, DECISIONS)},
        sources=len(json.loads(DECISIONS.read_text())),
        python="3.12",
        order="source symbol and native topological scheduler",
    )


def freeze():
    audit = json.loads((ART / "stage2/role_audit.json").read_text())
    data = [
        {k: r[k] for k in ("uid", "scope", "static", "model", "request")} for r in audit["rows"]
    ]
    if RECEIPTS.exists() and data != json.loads(RECEIPTS.read_text()):
        raise ValueError("role receipt drift")
    write(RECEIPTS, data)
    cfg = design()
    if SPEC.exists() and fingerprint(cfg) != fingerprint(json.loads(SPEC.read_text())):
        raise ValueError("treatment changed")
    write(SPEC, cfg)
    print(fingerprint(cfg), len(data), "role decisions")


def roles(uid, plan):
    entries = [r for r in json.loads(RECEIPTS.read_text()) if r["uid"] == uid]
    proposals = {x["scope"]: x for x in entries}
    expected = [r for r in plan if not is_test(r.scope)]
    admitted = {}
    for i, (group, messages) in enumerate(role_jobs(expected, limit=60)):
        job = dict(label=f"roles.{uid}.{i}", messages=messages, thinking=False, max_tokens=1300)
        request = sha256((MODEL + canonical(job)).encode()).hexdigest()
        for item in group:
            row = proposals.pop(item.scope)
            assert row["request"] == request and row["static"] == item.role
            if row["model"] is not None:
                admitted[item.scope] = Role(row["model"]).value
    assert not proposals and len(entries) == 60
    return admitted


def prepare(uid, root):
    proposal = json.loads(DECISIONS.read_text())[str(uid)]
    assert Lens(root, legacy_locations=True).digest == proposal["source"]
    rows = tickets(root)
    controls = {r.scope: r.role for r in rows}
    overrides = roles(uid, rows)
    unary = {r.scope: r.unary for r in rows if r.unary is not None}
    return controls, overrides, unary


def adapters(uid, root, arm, plan):
    if arm not in ARMS:
        raise ValueError("unknown arm")
    if arm in ("B", "U"):
        return configuration(arm, LIMIT), None, None, "plain"
    base, learned, _ = plan
    advisor = RolePolicy(base, learned if arm in OVERRIDES else {})
    advisor.roles.update({"src." + q: v for q, v in list(advisor.roles.items())})
    if arm in SOURCES:
        rule = "coarse"
        seed = build(uid, root, arm.removeprefix("A"), rule)
    else:
        rule = "plain"
        seed = RoutedSeed(limit=LIMIT, fallback=True)
    return configuration("H", LIMIT), advisor, seed, rule


def calculate(uid, root, arm, plan):
    cfg, advisor, injector, rule = adapters(uid, root, arm, plan)
    t = process_time_ns()
    raw, out, _, _ = solve(
        root,
        arm,
        (injector, None, advisor),
        cfg,
        refinement_cpu_ms=GUARD_MS if arm != "B" else None,
    )
    cpu = process_time_ns() - t
    entry = summarize(out)
    raw.update(
        uid=uid,
        arm=arm,
        project=NAMES[uid],
        max_queries=cfg.max_refinement_queries,
        policy_calls=sum(advisor.calls.values()) if advisor else 0,
        changed_role_calls=sum(advisor.calls[q] for q in advisor.changed) if advisor else 0,
        partition=dict(advisor.counts) if advisor else {},
        accepted=injector.decisions if injector else [],
        seeds=dict(injector.stats) if injector else {},
        receiver=evidence(out, injector, rule),
        local_budget=counters(out),
        cpu_s=round(cpu / 1e9, 6),
        entry=entry,
        design=fingerprint(design()),
        unary={} if arm in ("B", "U") else plan[2],
    )
    return raw, out


def digests(raw):
    return {
        k: fingerprint(raw[k])
        for k in ("edges", "raw", "types", "accepted", "receiver", "partition", "unary", "entry")
    }


def check(raw):
    assert raw["settled"] and not raw["exhausted"]
    assert sum(row[5] for row in raw["accepted"]) <= LIMIT
    assert raw["design"] == fingerprint(design())
    q = raw["local_budget"]
    if raw["arm"] == "B":
        assert not q
    else:
        assert q["cpu_limit_ms"] == GUARD_MS
        assert q["visited"] + q["deferred"] == q["scheduled"] <= LIMIT
        if q["deferred"]:
            print("CPU guard reached", raw["arm"], raw["project"], flush=True)


def show(raw):
    q = raw["local_budget"] or {}
    main = raw["entry"]["counts"]["Production"][0]
    print(
        raw["project"],
        raw["arm"],
        raw["cpu_s"],
        q.get("visited", 0),
        q.get("deferred", 0),
        main.get("pure_sites", 0),
        main.get("closed_from_open", 0),
        digests(raw)["edges"][:12],
        flush=True,
    )


def execute(uid, arms, replay):
    if uid not in DEV or set(arms) - set(ARMS):
        raise ValueError("unknown treatment or project")
    assert fingerprint(design()) == fingerprint(json.loads(SPEC.read_text()))
    root = mask(uid)
    plan = prepare(uid, root)
    for arm in arms:
        dest = DEST / arm / f"{uid}.json"
        if dest.exists() and not replay:
            raw = json.loads(dest.read_text())
        else:
            raw, _ = calculate(uid, root, arm, plan)
            check(raw)
            if replay:
                recorded = json.loads((PUB / "matched_replay.json").read_text())
                assert digests(raw) == recorded[f"{uid}.{arm}"]
            else:
                write(dest, raw)
        check(raw)
        show(raw)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    if sys.argv[1:] == ["prepare"]:
        freeze()
    elif sys.argv[1] in ("run", "replay"):
        for p in sys.argv[3:]:
            execute(int(p), sys.argv[2].split(","), sys.argv[1] == "replay")
    else:
        raise SystemExit("prepare, run or replay")
