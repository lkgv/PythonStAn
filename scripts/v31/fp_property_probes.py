"""Reconstruct requested, mismatched, disabled and exhaustive property controls."""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.v31.fp_dev_receipts import PUBLIC
from scripts.v31.fp_domain import digest
from scripts.v31.native import write

FILE = PUBLIC / "property_probes.json"
KINDS = ("disabled", "different", "directed", "exhaustive")


def program(p, direct, local, name, folder):
    source = p.SOURCE if direct else p.relay()
    line, *cols = p.position(source)
    expected = (p.HOST, p.TARGET, line)
    plan = p.FixpointPlan(enumerate_property_calls=name == "exhaustive")
    if name in ("directed", "different"):
        label = p.TARGET if name == "directed" else p.HOST
        key = ".".join(map(str, (line, *cols)))
        plan = p.FixpointPlan(queries=(p.Q(p.HOST, p.K.PROPERTY, key, (label,)),))
    out = p.run(folder, source, local, plan)
    s = out.pt_solver
    raw, published, links = p.report(out)
    receipt = dict(direct=direct, local=local, policy=name, source=digest(source), call=expected,
                   stored=expected in raw, exported=expected in published, links=len(links),
                   checks={}, open=False, retired=False, invalidated=False)
    if not links:
        assert not p.live(s)
        return receipt
    (ident, site, _), = links
    cert = s.contracts.owned[ident]
    w = cert.write
    link, = w.uses
    assert w.inputs_current(s) and not w.narrow and not cert.removed
    assert link.site == site and s._intern.get_atom(link.target).receiver_atom == link.source
    inputs = Counter(s._intern.get_slot(k).kind.name for k, _ in w.inputs)
    receipt.update(checks=inputs, open=bool(s.get_slot_val(w.slot).omega_open))
    s.invalidate_certificate(ident)
    raw, published, links = p.report(out)
    receipt.update(retired=not links and not p.live(s), invalidated=expected not in raw | published)
    return receipt


def sample():
    from tests.soundness import test_property_call as p
    with TemporaryDirectory() as folder:
        return [program(p, plain, local, k, Path(folder)) for plain in (True, False)
                for local in (True, False) for k in KINDS]


def check(data):
    assert len(data) == len({(r["direct"], r["local"], r["policy"]) for r in data}) == 16
    assert len({r["source"] for r in data}) == 2
    for r in data:
        assert r["policy"] in KINDS
        wanted = r["policy"] in ("directed", "exhaustive")
        assert r["links"] == int(wanted)
        for k in ("open", "retired", "invalidated", "stored", "exported"):
            assert r[k] is wanted
        if wanted:
            assert all(r["checks"].get(k) for k in ("PARAM", "FIELD_CONST", "CALL_TARGET_ANCHOR"))
    print("Property probes", len(data), sum(r["links"] for r in data), digest(data))


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"], ["--repeat"]):
        raise SystemExit("Use --build or --repeat to run the synthetic solvers")
    if sys.argv[1:] == ["--build"]:
        write(FILE, sample())
    panel = json.loads(FILE.read_text())
    check(panel)
    if sys.argv[1:] == ["--repeat"]:
        assert digest(sample()) == digest(panel)
