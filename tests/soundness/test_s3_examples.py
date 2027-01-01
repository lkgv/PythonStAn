"""No-network tests for the S6 post-solve transcript audit."""
from __future__ import annotations

import json

import pytest

from scripts.s3 import case_diff as capture, case_review as cases, examples as ex
from scripts.v31.s3_api import event


def bundle():
    request = {"messages": [{"role": "system", "content": "test"},
                            {"role": "user", "content": 'directory\nCurrent task\n{"menu":[]}'}]}
    row = {"site": "T", "request": ex.rid(request)}
    text = '{"members":[]}'
    answer = {"content": text, "status": "ok", "request_sha256": row["request"], "from_real_api": 1}
    decision = {"targets": [], "reason": "abstain", "normalized": 0,
                "sha256": ex.response_hash(text), "status": "ok"}
    expected = event(row, decision)
    return row, request, answer, decision, expected, 0


def test_public_record_never_contains_prompt_or_unparsed_response():
    facts = bundle()
    private = ex.envelope(*facts)
    public = ex.disclose(private, facts[-2])
    assert public["decoded"] == {"targets": []} and public["where"] == {"ticket": "T"}
    assert all(key not in public for key in ("metadata", "job", "raw", "vote", "prompt"))
    assert "directory" not in json.dumps(public) and public["category"] == "seed"


@pytest.mark.parametrize("field", ("response", "vote", "request", "receipt", "disclosure"))
def test_corruption_cannot_enter_example_set(field):
    row, req, resp, vote, published, index = bundle()
    if field == "response":
        resp["content"] = "{}"
    elif field == "request":
        req["messages"][1]["content"] += " "
    elif field == "vote":
        vote["targets"].append("other")
    elif field == "receipt":
        resp["from_real_api"] = 0
    with pytest.raises(AssertionError):
        private = ex.envelope(row, req, resp, vote, published, index)
        revealed = ex.disclose(private, published)
        assert field == "disclosure"
        revealed["decoded"]["targets"] = ["sample"]
        ex.validate(revealed, published, index)


def test_physical_proof_requires_the_exact_site_and_line():
    site = dict(stmt=4, scope="mod.f", span=[3, 4, 3, 7], mono=False, closed=False, owned=[],
                exact=["mod.g"], heuristic=["mod.h"])
    both = {("mod.f", "mod.h", 3), ("mod.f", "mod.g", 7)}
    view = capture.dispatch(site, both, both)
    assert view["exported"] == ["mod.h"] and view["joint"] == []
    both.add(("mod.f", "mod.g", 3))
    assert capture.dispatch(site, both, both)["joint"] == ["mod.g"]


def test_count_distinct_edges_over_a_role_batch_and_revisits_only_once():
    a, b = ["mod.f", "mod.g", 3], ["mod.f", "mod.h", 6]
    where = {"scopes": ["mod.f"]}
    ref = dict(scope_exports=[a, [*a[:2], 4]], scope_joint=[a])
    row = dict(scope_exports=[b], scope_joint=[b], receipt="signature", sites=[],
               requested=False, selection=None)
    case = dict(location=where, eligible=[1, 5], observed=[], arms={"P0": ref, "L": row}, query=None)
    assert cases.solver_effect(case, "L", "P0") == {
        "scope_exports_add": 1, "scope_exports_drop": 1, "scope_joint_add": 1, "scope_joint_drop": 1}
    plan = dict(eligible=6, plan=[0, 1], visits=[1], interpreted=[1, 1])
    arm = dict(receipt="signature", views={"Production": {"sites": {}}},
               execution=dict(schedule=plan, directions=[], proof={"linked": []}))
    score = cases.policy(case, arm, "L")
    assert score["scheduled"] == score["visited"] == score["interpreted"] == 1
    assert score["physical"] == score["active"] == 0
    arm["receipt"] = "other"
    with pytest.raises(AssertionError):
        cases.policy(case, arm, "L")


def test_physical_point_can_only_bind_the_intended_ticket():
    point = dict(span=["a.f", 2, 1, 2, 8], ticket="x", positions=[7], static="a.h", choices=["a.h"])
    case = dict(category="seed", where=dict(ticket="x"))
    inputs = {"records": {"a": point, "b": dict(point, ticket="y")}}
    loc = capture.at(case, inputs)
    assert loc["key"] == "a" and loc["first"] == "a.h" and loc["physical"] == [7]
    inputs["records"]["b"]["ticket"] = "x"
    with pytest.raises(ValueError):
        capture.at(case, inputs)


def test_plan_binds_json_encoded_system_and_prefix_including_the_marker():
    record = ex.envelope(*bundle())
    plan = dict(system=ex.digest("test"), prefix=ex.digest("directory\nCurrent task\n"))
    ex.registered_input(record, plan)
    with pytest.raises(AssertionError):
        ex.registered_input(record, dict(plan, system=ex.response_hash("test")))
    with pytest.raises(AssertionError):
        ex.registered_input(record, dict(plan, prefix=ex.digest("directory")))
