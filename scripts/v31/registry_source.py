"""Regenerate conditional map proofs and verify their consumer before inspecting observations."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from time import process_time_ns

from scripts.v31.native import DEV, NAMES
from scripts.v31.native_report import PUB, fingerprint
from scripts.v31.registry_lock import SCHEDULE, prepare
from scripts.v31.trial_tables import store

from pythonstan.clients_and_eval.normal_contracts_v31 import identity
from pythonstan.clients_and_eval.registry_lookup_v31 import (
    Lookup,
    Verdict,
    answer,
    checked,
    encode,
    label,
    path_of,
)
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.claims_v31 import eligible
from pythonstan.tcb_core.gates.houdini_v31 import joint
from pythonstan.tcb_core.gates.registry_v31 import OutsideFragment, derive
from pythonstan.untrusted_llm.contracts_v31 import enumerate_claims

PROOFS = PUB / "registry_proofs.json"
ABSENT = "__pyxis_absent_control__"


def old(index, q):
    fn = eligible(index, q)
    if not fn:
        return []
    proof = joint(index, enumerate_claims(fn))
    return sorted(
        [list(c.fact) for c in proof.survivors if c.is_return and c.fact[0] in ("outer", "keys")]
    )


def prove(index, q):
    reference = old(index, q)
    try:
        cert = derive(index, q)
    except OutsideFragment as error:
        return dict(earlier=reference, cases=[], refused=str(error), sites=[])
    terms = {e for c in cert.cases for e in c.entries}
    assert all(e.key != ABSENT for e in terms)
    rows = [encode(c) for c in cert.cases]
    sites = sorted(label(e.site) for e in terms if e.call)
    return dict(earlier=reference, cases=rows, refused="", sites=sites)


def query(index, body, hints, keys, path):
    rows = []
    for key in sorted(keys | {ABSENT}):
        req = Lookup(body, path, key)
        result = answer(index, req, hints, closed_dispatch=True, fresh_normal_return=True)
        assert answer(index, req, hints, closed_dispatch=True).verdict == Verdict.OPEN
        assert answer(index, req, hints, fresh_normal_return=True).verdict == Verdict.OPEN
        assert result.premise is None or result.premise == req
        rows.append([key, result.verdict.value, sorted(label(e.site) for e in result.sources)])
    return rows


def consume(index, q, hints):
    try:
        cert = derive(index, q)
    except OutsideFragment:
        return dict(admitted=[], plain=[], per_path=[])
    paths = [path_of(c) for c in cert.cases]
    keys = {e.key for c in cert.cases for e in c.entries}
    assert ABSENT not in keys
    body = identity(index, q)
    kept = checked(cert, hints)
    return dict(
        admitted=[i for i, c in enumerate(cert.cases) if c in kept],
        plain=query(index, body, hints, keys, None),
        per_path=[query(index, body, hints, keys, p) for p in paths],
    )


def trial(index, names):
    """Report process time without imports, source indexing, serialization or lookup queries."""
    rounds = []
    for _ in range(5):
        initial = process_time_ns()
        data = {q: prove(index, q) for q in names}
        rounds.append(process_time_ns() - initial)
    for name, row in data.items():
        row["control"] = consume(index, name, row["cases"])
    return data, rounds


def run(root, record=False):
    plan, _ = prepare(root)
    assert plan == json.loads(SCHEDULE.read_text())
    result = {}
    times = {}
    for uid in DEV:
        group = plan["projects"][str(uid)]
        lens = Lens(root / str(uid))
        assert group["source"] == lens.digest
        names = [r["scope"] for r in group["items"]]
        cells, elapsed = trial(lens, names)
        result[str(uid)] = cells
        times[str(uid)] = elapsed
        print(
            NAMES[uid],
            "eligible",
            len(cells),
            "covered",
            sum(bool(c["cases"]) for c in cells.values()),
            flush=True,
        )
    if record:
        store("registry_proofs", result)
        store("registry_cost_ns", times)
    assert fingerprint(json.loads(PROOFS.read_text())) == fingerprint(result)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["record"]):
        raise SystemExit("Supply the full masked root and optionally record")
    run(Path(sys.argv[1]), len(sys.argv) == 3)
