"""Verify policy construction before any solve in a registered campaign."""

from __future__ import annotations

from scripts.s3.coupled9.inventory import IDS, PANEL, sources
from scripts.s3.coupled9.policy import build
from scripts.v31.fp_domain import digest
from scripts.v31.input_audit import files


def compare(m):
    guided = m["L"]
    allocated = m["Allocate"]
    assert guided["legacy_quota"] == allocated["legacy_quota"]
    assert {k: v[1] for k, v in guided["auxiliary"].items()} == {
        k: v[1] for k, v in allocated["auxiliary"].items()
    }
    for x, y in (
        ("L", "CL"),
        ("P0", "C0"),
        ("L", "Scan"),
        ("L", "NoV"),
        ("P0", "Allocate"),
        ("L", "-V"),
    ):
        assert m[x]["roles_sha256"] == m[y]["roles_sha256"]
        if y != "Allocate":
            assert m[x]["selection_sha256"] == m[y]["selection_sha256"]
        if y in ("CL", "C0"):
            assert m[x]["queries_sha256"] == m[y]["queries_sha256"]
    assert not m["NoV"]["queries"]
    assert m["-V"]["auxiliary"] == m["P0"]["auxiliary"]
    assert m["Scan"]["witness_offers"] >= guided["witness_offers"]
    for arm in ("L", "ProofScan", "OpenScan", "Scan"):
        t = m[arm]
        assert t["legacy_digest"] == guided["legacy_digest"]
        assert all(
            guided[k] == t[k] for k in ("native_roles", "selection", "ballots", "roles_sha256")
        )
    assert m["ProofScan"]["auxiliary"] == guided["auxiliary"]
    assert m["OpenScan"]["queries_sha256"] == guided["queries_sha256"]
    assert m["Scan"]["auxiliary"] == m["OpenScan"]["expanded"] == m["StaticScan"]["auxiliary"]
    assert m["OpenScan"]["expanded_queries"] == m["Scan"]["queries"][m["Scan"]["legacy_used"] :]
    assert not m["StaticScan"]["legacy_model"] and not m["StaticScan"]["ballots"]
    assert m["StaticScan"]["selection"] == allocated["selection"]
    assert m["StaticScan"]["native_roles"] == allocated["native_roles"]
    assert m["StaticScan"]["legacy_digest"] == allocated["legacy_digest"]
    assert all(
        r["exhaustive_property"] == (n in ("ProofScan", "Scan", "StaticScan")) for n, r in m.items()
    )


def signature(meta):
    return dict(
        plan=digest(meta),
        seeds=meta["selection_sha256"],
        roles=meta["roles_sha256"],
        queries=meta["queries_sha256"],
        extra=meta["expanded_queries_sha256"],
        auxiliary=meta["witness_offers"],
        expansion=meta["expanded_offers"],
        quota=meta.get("legacy_quota"),
        uses_ballots=meta["legacy_model"],
    )


def inspect(uid, mode, labels=PANEL):
    assert uid in IDS and mode in ("full", "library")
    assert set(labels) <= set(PANEL)
    meta = {}
    hashes = set()
    links = sources(uid)
    for arm in labels:
        root, _, _, _, row = build(uid, mode, arm, links)
        meta[arm] = row
        hashes.add(digest(files(root)))
        if not row["legacy_model"]:
            assert not row["ballots"]
        print(
            "plan",
            uid,
            mode,
            arm,
            signature(row)["plan"][:16],
            row["witness_offers"],
            row["expanded_offers"],
            flush=True,
        )
    assert len(hashes) == 1
    if set(labels) == set(PANEL):
        compare(meta)
    return dict(
        source=hashes.pop(), links=links, plans={arm: signature(row) for arm, row in meta.items()}
    )
