"""Do not infer native backing from the client's independent exact label."""

import json

import pytest

from scripts.v31.fp_invocation_witness import OUTPUT, verify
from scripts.v31.fp_native_support import bridge, signed, support_counts


def test_same_line_support_and_two_distinct_sources():
    row = dict(
        raw=[("src.m:f", "m:A.g", 4, "Exact"), ("m.f", "m:A.g", 4, "HeuristicSeed"),
             ("m.f", "m.h", 7, "Exact"), ("m.f", "m.new", 3, "Exact")],
        edges=[("m.f", "m.A.g", 4, "Exact"), ("m.f", "m.h", 8, "Exact"),
               ("m.f", "m.j", 10, "Exact"), ("m.f", "m.k", 11, "HeuristicSeed")],
        dispatch=dict(supported=[("a", 37, "m.f", "m.A.g", 4, True)]),
    )
    g = bridge(row, "Production")
    assert g["joint"] == g["linked"] == g["dual"] == {("m.f", "m.A.g")}
    assert g["divergent"] == {("m.f", "m.h")}
    assert g["raw_only"] == {("m.f", "m.new")}
    assert g["client_only"] == {("m.f", "m.j")}
    assert support_counts(g, {("m.f", "m.j")})["joint"]["hits"] == 0
    assert signed(g, g, g["exported"])["exact"]["common"] == 3
    row["dispatch"]["supported"].append(("b", 23, "m.f", "m.h", 8, True))
    with pytest.raises(AssertionError):
        bridge(row, "All")


def test_field_proof_evidence_and_falsification():
    rows = json.loads(OUTPUT.read_text())
    verify(rows)
    r = rows["requested/L"]["checks"]
    assert len({(x["caller"], x["callee"]) for x in r}) == 46
    assert sum(x["witnessed"] for x in r) == 58
    next(x for x in r if x["production"])["stmt"] += 1
    with pytest.raises(AssertionError):
        verify(rows)
