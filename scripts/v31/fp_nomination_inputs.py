"""Inspect proof operands before any seed contribution. Writes no solver result."""
from __future__ import annotations

import sys
from unittest.mock import patch

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.lattice import intern_table as ids
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_library import library
from scripts.v31.fp_matrix import calculate
from scripts.v31.fp_policy import dev_config
from scripts.v31.input_audit import files, require_tree
from scripts.v31.native import DEV, canonical, is_test, write

DEST = WORK / "nomination78"


class Captured(BaseException):
    """Diagnostic cancellation after a complete snapshot and before further passes."""


def target(ctx, call):
    return ctx.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))


def describe(ctx, slot):
    if slot is None:
        return None
    value = ctx.s.get_slot_val(slot)

    def terms(atoms):
        return [(i, k.kind.name, k.qualname, k.alloc_stmt_id, k.receiver_atom)
                for i in atoms if (k := ctx.slots.get_atom(i))]

    return dict(index=slot, exact=terms(value.v_exact), heuristic=terms(value.v_heur),
                ports=len(value.omega_open))


def operand(ctx, unit, name, sid, depth=0):
    found = ctx.single(unit, name, sid)
    value = describe(ctx, ctx.source(unit, name))
    step = dict(label=name, value=value, origins=len(ctx.writers[unit.scope_id, name]))
    if found is None or depth >= 5:
        return [step]
    step.update(kind=type(found).__name__, source=_span(found), sid=found.stmt_id,
                anchor=describe(ctx, ctx.anchor(found)))
    if isinstance(found, ir.IRLoadAttr):
        step["attribute"] = found.attr_name
        base = found.base_var
    elif isinstance(found, ir.IRCopyVar):
        base = found.source
    elif isinstance(found, ir.IRCallStmt):
        step["call"] = describe(ctx, target(ctx, found))
        base = found.func_var
    else:
        return [step]
    return [step] + operand(ctx, unit, base, found.stmt_id, depth + 1)


def table(ctx, plan):
    frames = ctx.s._frames
    for u in ctx.s._scopes.values():
        q = canonical(u.qualname)
        if is_test(q):
            continue
        for call in u.stmts:
            if not isinstance(call, ir.IRCallStmt):
                continue
            key = (q, *_span(call))
            if key not in plan:
                continue
            sid = call.stmt_id
            paths = operand(ctx, u, call.func_var, sid)
            active = [u.scope_id in f for f in (frames.scopes, frames.active, frames.clean)]
            yield dict(
                key=key, site=sid, scope_id=u.scope_id, signed=ctx.signed(u.qualname) is u,
                frames=active, target=describe(ctx, target(ctx, call)), operands=paths,
                raw=sorted((e.callee_qualname, e.provenance) for e in ctx.s._calls_by_stmt.get(sid, ())),
            )


def run(uid, mode, arm):
    assert uid in DEV and mode in ("full", "library") and arm in ("P0", "L")
    dest = DEST / mode / arm / f"{uid}.json"
    if dest.exists():
        raise FileExistsError(dest)
    root = MASK / str(uid)
    require_tree(uid, root)
    if mode == "library":
        root = library(uid, root)
    config = dev_config(uid, arm, root, mode)
    plan = config[1].plan
    choices = [[k, v] for k, v in sorted(plan.items())]
    original = AdmittedContracts.propagate

    def capture(checker):
        original(checker)
        ctx = checker.ctx
        assert ctx.s.settled_publication() is not None
        rows = list(table(ctx, plan))
        data = dict(uid=uid, arm=arm, mode=mode, source=digest(files(root)), offers=choices, rows=rows)
        print(uid, mode, arm, len(choices), len(rows), choices[0][:1], flush=True)
        write(dest, data)
        raise Captured()

    with patch.object(AdmittedContracts, "propagate", capture):
        try:
            calculate(root, uid, arm, config)
        except Captured:
            return
        raise AssertionError("No gate pass")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Use UID MODE ARM with assertions enabled")
    run(int(sys.argv[1]), *sys.argv[2:])
