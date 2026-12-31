"""Compare ordinary import resolution to the package re-export rule independently."""
from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace

from scripts.v31.fp_callable_trial import project
from scripts.v31.fp_directory import MASK, WORK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN, calculate
from scripts.v31.fp_pairs import check
from scripts.v31.fp_policy import dev_config
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, write

TREATMENTS = ("ordinary", "package")


def commitments(out, edges):
    s = out.pt_solver
    assert s.settled_publication() is not None
    claims = {}
    for owner in s.contracts.owned.values():
        w = owner.write
        if w.family != "PackageClass":
            continue
        assert not w.narrow and not owner.removed and w.inputs_current(s)
        site = s._intern.get_slot(w.slot).owner_id
        ident, = w.exact.v_exact
        atom = s._intern.get_atom(ident)
        value = s.get_slot_val(w.slot)
        assert value.v_exact.contains(ident)
        claims[str(site)] = (atom.qualname, len(w.inputs), bool(value.omega_open))
    allocations = Counter(e.callee_qualname for _, e in s.call_edges_by_statement()
                          if e.provenance == "Exact")
    names = sorted({name for name, _, _ in claims.values()})
    inspection = project(out, edges)
    return dict(inspection, claims=claims, uses={key: allocations[key] for key in names})


def session(root, uid, mode, arm, cfg, name):
    raw = calculate(root, uid, arm, cfg, project=commitments)
    check(raw)
    observed = raw["projection"]
    assert observed["policies"]["closed"] == raw["reach"]["after"]
    raw["intervention"] = name
    raw["claims_sha256"] = digest(observed["claims"])
    path = WORK / ("export_" + name) / mode / arm / f"{uid}.json"
    assert not path.exists()
    write(path, raw)
    print(uid, mode, arm, name, len(observed["claims"]), raw["solver_s"],
          raw["domain"]["inserted"], raw["dispatch"]["owned"], raw["dispatch"]["omitted"],
          flush=True)


def configuration(root, uid, mode, arm, enabled):
    cfg, seed, advisor, info = dev_config(uid, arm, root, mode)
    options = cfg.pointer
    plan = replace(options.fixpoint, package_classes=enabled)
    new = replace(cfg, pointer=replace(options, fixpoint=plan))
    return new, seed, advisor, info


def run(uid, name, arm):
    assert uid in DEV and name in TREATMENTS and arm in MAIN[2:]
    root = MASK / str(uid)
    require_tree(uid, root)
    config = configuration(root, uid, "full", arm, name == "package")
    session(root, uid, "full", arm, config, name)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Use UID TREATMENT ARM with assertions enabled")
    run(int(sys.argv[1]), *sys.argv[2:])
