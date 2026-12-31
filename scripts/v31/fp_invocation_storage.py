"""Capture a fresh native invocation reading for each of the coupled solver outputs."""
from __future__ import annotations

import json
import sys
from dataclasses import asdict
from unittest.mock import patch

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.invocation_graph_v31 import invocation_graph
from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from scripts.v31 import fp_decorator_trial as matched
from scripts.v31 import fp_micro_interventions as baseline
from scripts.v31.fp_domain import digest
from scripts.v31.native import graph_rows

NAME = "entry_store"


def _released(s, signed, before):
    facts = []
    for fact in signed.native.facts:
        e = fact.edge
        assert e.provenance == "Exact" and e.caller_scope == s._scopes[fact.host].qualname
        assert e.callee_qualname == s._scopes[fact.target].qualname
        origin, = (st for st in s._scopes[fact.host].stmts if st.stmt_id == fact.statement)
        pos = origin.span
        assert e.callsite_line == pos.start_line
        facts.append((fact.host, fact.statement, fact.target, fact.operation, e.caller_scope,
                      e.callee_qualname, pos.start_line, pos.start_col, pos.end_line, pos.end_col,
                      (fact.statement, e) in before))
    released = {(*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line)
                for e in signed.evidence}
    assert released == {(k[4], k[5], k[6]) for k in facts}
    assert all(e.provenance == "Exact" for e in signed.evidence)
    return facts


def observe(output, edges, entry):
    s = output.pt_solver
    revision = s.settled_publication()
    assert revision is not None
    before = s.call_edges_by_statement()
    steps = s.step_count() if hasattr(s, "step_count") and callable(s.step_count) else None
    signed = invocation_graph(output, *entry)
    assert signed.ordinary == edges
    assert signed.native.revision is revision
    assert before == s.call_edges_by_statement()
    if steps is not None:
        assert steps == s.step_count()
    assert s.settled_publication() is revision
    detail = signed.native.certificate
    if detail is None:
        assert signed.native.reason and not signed.evidence and not signed.native.facts
    else:
        assert detail.entry == ".".join(entry) and signed.native.reason is None
    facts = _released(s, signed, before)
    records = TypeInferenceClient().extract_project_types(output, current=True)
    fresh = sorted((v.module, v.lexical_scope, v.var_location, v.inferred_types, v.has_open_boundary)
                   for v in records)
    return dict(statement_facts=sorted(facts), witness=digest(asdict(detail)) if detail else None,
                data=list(detail.data_digests) if detail else [], types=digest(fresh),
                refusal=signed.native.reason, added=graph_rows(signed.evidence))


def solve(root, uid, entry, arm, stage, changes):
    original = baseline.projection

    def project(roots, out, edges):
        audited = original(roots, out, edges)
        payload = observe(out, edges, entry)
        assert original(roots, out, edges) == audited
        return dict(audited, invocation=payload)

    with patch.object(baseline, "projection", project):
        row = _solve(root, uid, entry, arm, stage, changes)
    older = baseline.ROOT / "unified" / stage / arm / f"{uid}.json"
    prior = json.loads(older.read_text())
    payload = row["projection"]["invocation"]
    assert payload["types"] == digest(row["types"])
    for k in ("entry", "raw", "edges", "types", "reach", "domain", "frames", "dispatch",
              "accepted", "admissions", "attempts", "selection_sha256", "queries_sha256",
              "roles_sha256", "source_sha256"):
        assert digest(row[k]) == digest(prior[k]), (uid, arm, k)
    assert digest(prior["projection"]) == digest({k: v for k, v in row["projection"].items()
                                                  if k != "invocation"})
    return row


_solve = matched.solve


def run(arm, selected):
    with patch.object(matched, "TREATMENT", NAME), patch.object(matched, "solve", solve):
        matched.run(arm, selected)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or sys.argv[2] != NAME:
        raise RuntimeError("Run ARM entry_store with CPython 3.12 and assertions")
    run(sys.argv[1], set(sys.argv[3:]))
