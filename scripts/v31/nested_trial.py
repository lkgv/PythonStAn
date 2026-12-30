"""Two nested calls on the same printed line, with independent receipt omissions."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31 import anchor_trial
from scripts.v31.matched import LIMIT
from scripts.v31.native import canonical, write
from scripts.v31.native_report import fingerprint

from pythonstan.tcb_core.lattice.intern_table import AtomId
from pythonstan.untrusted_llm import routed_seed as router
from pythonstan.untrusted_llm.native_links_v31 import ir_span

TASK = 28
SCOPE = "wtforms.csrf.session.SessionCSRF.validate_csrf_token"
CLOCK = "wtforms.csrf.session.SessionCSRF.now"
LINE = 59
STMTS = (545, 548)
MASKS = ("11", "10", "01", "00")


def hit(row):
    return canonical(row[0]) == SCOPE and row[1] == LINE and canonical(row[4]) == CLOCK


def blocked(rows, mask):
    if mask not in MASKS:
        raise ValueError("Unknown nested-call control")
    picked = {s: [] for s in STMTS}
    for row in rows:
        if hit(row):
            assert len(row) == 6 and row[5] and row[2] in picked
            picked[row[2]].append(row[3])
    slots = []
    for s in STMTS:
        (slot,) = picked[s]
        slots.append(slot)
    assert len(set(slots)) == len(slots)
    return {v for b, v in zip(mask, slots, strict=True) if b == "0"}


def withhold(verified, rows, mask):
    omitted = blocked(rows, mask)
    approved = [r for r in rows if r[5]]
    for receipt, row in zip(verified, approved, strict=True):
        assert receipt.accepted and receipt.target_slot == row[3]
    slots = [q.target_slot for q in verified]
    assert omitted <= set(slots) and len(slots) == len(set(slots))
    return tuple(q for q in verified if q.target_slot not in omitted)


def apply(original, mask):
    def prepare(injector, ports, symbols, intern, norm):
        n = len(injector.decisions)
        proposals = original(injector, ports, symbols, intern, norm)
        return withhold(proposals, injector.decisions[n:], mask)

    return prepare


def detail(out, owner, stmt, slot):
    pts = out.pt_solver
    raw = pts.get_slot_val(slot)
    trace = pts.call_site_evidence(owner.scope_id, stmt.stmt_id)
    entries = pts.call_edges_by_statement()

    def names(bits):
        return sorted({canonical(out.intern.get_atom(AtomId(a)).qualname) for a in bits})

    return dict(
        slot=slot,
        stmt=stmt.stmt_id,
        span=ir_span(owner.qualname, stmt),
        positional=len(stmt.pos_args),
        keywords=len(stmt.kw_args),
        open_ports=len(raw.omega_open),
        heuristic=names(raw.v_heur),
        exact=names(raw.v_exact),
        errors=sorted({e.kind.value for e in trace.binding_errors}),
        closed=raw.is_closed_exact(),
        target_closed=trace.callee_closed,
        links=sorted(
            {(canonical(e.callee_qualname), e.provenance) for s, e in entries if s == stmt.stmt_id}
        ),
    )


def evidence(out, raw, mask):
    owners = [out.sym_index.get_scope_unit(s) for s in out.sym_index.scope_ids_in_project()]
    (owner,) = [scope for scope in owners if canonical(scope.qualname) == SCOPE]
    slots = {row[2]: row[3] for row in raw["accepted"] if hit(row)}
    mapping = {st.stmt_id: st for st in owner.stmts}
    entries = [detail(out, owner, mapping[s], slots[s]) for s in STMTS]
    assert set(slots) == set(STMTS)
    return dict(mask=mask, items=entries, forwarded=LIMIT - mask.count("0"))


def case(base, dest, scoring, arm, mask):
    file = Path(arm) / f"{mask}.json"
    if (dest / file).exists() or (dest / "unscored" / file).exists():
        raise FileExistsError(file)
    original = router.RoutedSeed.propose_verified_seeds
    with patch.object(router.RoutedSeed, "propose_verified_seeds", apply(original, mask)):
        raw, out = anchor_trial.execute(base / str(TASK), TASK, arm, "global")
    assert sum(k[5] for k in raw["accepted"]) == LIMIT
    raw["intervention"]["nested"] = evidence(out, raw, mask)
    raw["published"] = anchor_trial.signature(raw)
    raw["unscored_hash"] = fingerprint(raw)
    write(dest / "unscored" / file, raw)
    anchor_trial.score(raw, out, scoring)
    write(dest / file, raw)
    print(
        arm,
        mask,
        len(raw["edges"]),
        raw["activation"]["open_seed_accepted"],
        raw["inclusion"]["certified_closed_violations"],
        flush=True,
    )


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 4:
        raise SystemExit("Use hash seed 0, masked sources, results folder and scoring tree")
    for label in anchor_trial.GLOBAL:
        for bits in MASKS:
            case(*map(Path, sys.argv[1:]), label, bits)
