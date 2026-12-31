"""Route original unsigned position choices to an independent property check."""
from __future__ import annotations

import sys
from dataclasses import replace
from unittest.mock import patch

from pythonstan.tcb_core.gates.fixpoint_v31 import AdmittedContracts
from pythonstan.tcb_core.options import ContractKind as K, ContractQuery as Q
from scripts.v31.fp_directory import MASK
from scripts.v31.fp_domain import digest
from scripts.v31.fp_matrix import MAIN
from scripts.v31.fp_package_trial import configuration, session
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV

TREATMENTS = ("route", "enumerate", "isolated")


def queries(plan):
    for span, entries in sorted(plan.items()):
        scope, *loc = span
        subject = ".".join(map(str, loc))
        for label, _ in entries:
            yield Q(scope, K.PROPERTY, subject, (label.replace(":", "."),))


def configure(root, uid, mode, arm, name):
    cfg, seed, advisor, info = configuration(root, uid, mode, arm, name != "isolated")
    plan = cfg.pointer.fixpoint
    asks = () if arm == "-V" or name == "enumerate" else tuple(queries(seed.plan))
    new = replace(plan, queries=plan.queries + asks,
                  enumerate_property_calls=arm != "-V" and name == "enumerate")
    provenance = [(q.scope, q.subject, q.members) for q in asks]
    info = dict(info, proof_direction=provenance, direction_sha256=digest(provenance),
                verify_all=new.enumerate_property_calls, export_rule=new.package_classes)
    return replace(cfg, pointer=replace(cfg.pointer, fixpoint=new)), seed, advisor, info


def phase(s):
    publication = s.settled_publication()
    assert publication is not None
    supported = {(cid, site) for cid, site, _ in s.contracts.supported_edges(s)}
    records = []
    for cid, owner in s.contracts.owned.items():
        w = owner.write
        if not w.family.endswith(("PropertyInvocation", "FieldInvocation", "CachedInvocation")):
            continue
        for link in w.uses:
            assert not owner.removed and not w.narrow and not w.use_only
            assert w.inputs_current(s) and all(not v.v_heur for _, v in w.inputs)
            atom = s._intern.get_atom(link.target)
            assert atom.receiver_atom == link.source
            records.append((link.site, atom.qualname, len(w.inputs),
                            bool(s.get_slot_val(w.slot).omega_open), (cid, link.site) in supported))
    assert s.settled_publication() is publication
    return dict(counters=dict(s.contracts.counters), owners=sorted(records))


def run(uid, name, arm):
    assert uid in DEV and name in TREATMENTS and arm in MAIN[2:]
    root = MASK / str(uid)
    require_tree(uid, root)
    config = configure(root, uid, "full", arm, name)
    stages = []
    config[3]["direction_settlements"] = stages
    original = AdmittedContracts.propagate

    def measure(checker):
        result = original(checker)
        s = checker.ctx.s
        if s.settled_publication() is not None:
            stages.append(phase(s))
        return result

    with patch.object(AdmittedContracts, "propagate", measure):
        session(root, uid, "full", arm, config, name)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Use UID TREATMENT ARM with assertions enabled")
    run(int(sys.argv[1]), *sys.argv[2:])
