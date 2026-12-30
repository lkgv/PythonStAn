"""After-the-fact test observations are independent of proof search."""

from __future__ import annotations

import json
from copy import deepcopy

import pytest
from scripts.v31 import path_report as pr, path_sources as ps, path_validation as pv

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.contracts_v31 import enumerate_claims

CODE = """
class Top:
    def asdict(self):
        return {'a': self.bottom.asdict(), 'b': self.fallback()}
class Bottom:
    def asdict(self):
        return {'yes':1, 'also':3}
"""


def sample(tmp_path, code=CODE):
    (tmp_path / "m.py").write_text(code)
    index = Lens(tmp_path)
    cs = [c for f in index.defs.values() for c in enumerate_claims(f)]
    graph = json.loads(json.dumps(ps.build_one(index, ps.by_name(index), cs)))
    return graph, index.digest, cs


def test_exact_matching_and_exclusion_when_names_collide(tmp_path):
    graph, digest, cs = sample(tmp_path)
    q, g = ps.decode(graph, digest, cs)
    items = pr.observed(q, g)
    counts = pr.count(q, g, items)
    assert counts["proposed_sites"] == 1 and counts["depth_1"] == 4
    assert counts["nested_present"] == 2 and counts["nested_without_dispatch"] == 0
    assert counts["override_checks"] == counts["truncated_checks"] == 3
    code = CODE + "\nclass bottom:\n    def asdict(self):\n        return {'x':1,'y':2}\n"
    assert not sample(tmp_path, code)[0]["guards"]


def test_missing_candidate_stays_open(tmp_path):
    graph, digest, cs = sample(tmp_path, CODE.replace("self.bottom.", "self.unknown."))
    q, g = ps.decode(graph, digest, cs)
    assert not g
    assert not pr.count(q, g, pr.observed(q, g))["nested_present"]


@pytest.mark.parametrize("key", ["shape", "site", "unproved", "open", "duplicate"])
def test_replay_rejects_inconsistent_graph(tmp_path, key):
    graph, digest, cs = sample(tmp_path)
    if key == "shape":
        graph["shapes"][0]["keys"].append("extra")
    elif key == "site":
        graph["guards"][0]["site"]["span"][0] += 1
    elif key == "unproved":
        graph["guards"][0]["direct"][0]["scope"] = "m.Missing.asdict"
    elif key == "open":
        graph["guards"][0]["open"] = True
    else:
        graph["guards"] *= 2
    with pytest.raises(AssertionError):
        ps.decode(graph, digest, cs)


@pytest.fixture
def trace(tmp_path):
    source = tmp_path / "furl.py"
    source.write_text(CODE)
    sites = pv.coordinates(source)
    top = "furl.furl.Top.asdict"
    base = "furl.furl.Bottom.asdict"

    def node(q, keys, calls):
        return dict(
            scope=q, line=sites[q]["line"], normal=True, mapping=True, keys=keys, calls=calls
        )

    child = node(base, ["also", "yes"], [])
    outer = node(
        top, ["a", "b"], [dict(keys=["a"], span=list(sites[top]["calls"]["a"]), result=child)]
    )
    return sites, outer


@pytest.mark.parametrize(
    "case", ["nonmapping", "exception", "different_key", "ambiguous", "moved", "wrong_body"]
)
def test_runtime_link_requires_identity_and_location(trace, case):
    sites, raw = trace
    item = deepcopy(raw)
    link = item["calls"][0]
    if case == "nonmapping":
        link["result"]["mapping"] = False
    elif case == "exception":
        item["normal"] = False
    elif case == "different_key":
        link["keys"] = ["b"]
    elif case == "ambiguous":
        link["keys"] = ["a", "b"]
    elif case == "moved":
        link["span"][1] += 1
    else:
        link["result"]["line"] += 1
    with pytest.raises(AssertionError):
        pv.trace(item, sites)


def test_observed_projection_does_not_erase_override_case(trace):
    sites, raw = trace
    rec = pv.group(dict(returns=[raw, raw]), sites)
    assert len(rec) == 1 and rec[0]["repeated"] == 2
    node = rec[0]["root"]
    c = dict(root=node["body"], path=["a", "yes"], direct=["furl.furl.Bottom.asdict"], present=True)
    assert pv.classify_projection(node, c) == "match"
    assert pv.classify_projection(node, dict(c, present=False)) == "conflict"
    assert pv.classify_projection(node, dict(c, direct=["m.Other.asdict"])) == "alternative"
    assert pv.classify_projection(node, dict(c, path=["b", "yes"])) == "uncovered"
