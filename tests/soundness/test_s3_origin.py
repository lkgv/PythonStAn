"""An origin read cannot alter the current publication or the projected client."""
from __future__ import annotations

import pytest

from pythonstan.clients_and_eval.type_inference_client import TypeInferenceClient
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from scripts.s3 import origin_capture as capture, origin_join as join, origin_review as review

CODE = """def compute(lookup, flag):
    value = None
    if flag:
        value = lookup.item
    def enclosed():
        return value
    return enclosed()

def handled(read):
    try:
        return read()
    except ValueError:
        pass

class Box:
    item = 4

compute(Box(), 1)
handled(compute)
"""


@pytest.mark.parametrize("local", (False, True))
def test_post_solution_only(tmp_path, local):
    (tmp_path / "sample.py").write_text(CODE)
    out = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=local)
    client = TypeInferenceClient()
    snap = out.pt_solver.settled_publication()
    before = client.extract_project_types(out, current=True)
    origin = out.read_current(capture.inspect)
    assert before == client.extract_project_types(out, current=True)
    assert origin == out.read_current(capture.inspect)
    assert snap is not None and out.pt_solver.settled_publication() is snap
    bodies = {name: body for mod, name, _, _, body in origin["scopes"]}
    writers = bodies["compute"]["value"][-1]
    assert [item[1] for item in writers] == [2, 4]
    assert "cell" in bodies["compute"]["value"][2]
    _, inner = [k for k in bodies if k.startswith("compute")]
    assert "free" in bodies[inner]["value"][2]
    assert bodies["handled"]["<return>"][-1][0][2] == "IRReturnStmt"
    for item in origin["values"]:
        assert not (item["closed"] and item["ports"])


def value(name=None, ports=0):
    return dict(exact=[name] if name else [], ports=ports, closed=not ports,
                speculative=[], empty=not name and not ports)


@pytest.mark.parametrize("raw, final, kind", [
    (value("int", 1), value("int"), "open_to_closed"),
    (value(), value("tuple"), "empty_to_closed"),
    (value("A"), value("B"), "changed_closed"),
    (value("A"), value("A"), "same_closed"),
    (value("A"), value("A", 1), "incomplete"),
])
def test_no_credit_for_missing_or_ambiguous_evidence(raw, final, kind):
    lexical = {"x": [0, 1, ["local"], [[3, 2, "IRCopyVar", ["y"], None]]]}
    trace = join.path(lexical, "x", [raw, final])
    case = dict(records=[[]], traces=[trace])
    assert review.explain(case, True)["origin"] == kind
    assert review.explain(case, False)["origin"] == "different_types"
    assert review.explain(dict(case, traces=[trace, trace]), True)["origin"] == "ambiguous_or_missing"
    assert review.explain(dict(case, records=[]), True)["origin"] == "ambiguous_or_missing"
    trace["projected"] = dict(final, closed=True, ports=1)
    with pytest.raises(AssertionError):
        review.explain(case, True)


def test_cannot_swap_build_or_lose_coordinate():
    case = {"site": ["x", "f", "arg"], "production": True, "predicted": ["int"], "missed": ["float"]}
    proof = dict(uid=39, mode="library", label="L", inputs="source", receipt="first", signatures={"types": "A"},
                 views={"Production": dict(flags=[case])})
    artifact = dict(label="39:library:L:200", source="source", comparison="first", signature_set={"types": "B"},
                    costs=dict(solver_cpu_ns=1, cpu_ns=2, process_ns=3), cpu_ns=1,
                    scopes=1, distinct_values=1, artifact="repeat", cases=[case])
    row, detail = review.comparisons(proof, artifact)
    assert not row["equal"] and detail[0]["origin"] == "different_types"
    for change in (dict(cases=[]), dict(label="39:full:L:200"), dict(source="other"), dict(comparison="other")):
        with pytest.raises(AssertionError):
            review.comparisons(proof, dict(artifact, **change))
