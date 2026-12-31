"""The static control can break top-weight ties, never infer a closed target."""

import ast

import pytest
from scripts.v31.inheritance_checks import validate_metrics, validate_run
from scripts.v31.inheritance_panel import compare, subsets, verify_input
from scripts.v31.inheritance_votes import choose, count, defined, origin, receipt

from pythonstan.frontend.semantic_index_v31 import Lens


@pytest.fixture
def lens(tmp_path):
    (tmp_path / "library.py").write_text("""
class A:
    def f(self): return 7
class B(A): pass
class C(B): pass
class E(A):
    async def f(self): pass
class D(E): pass
class Shadow(A):
    f = None
class Duplicate(A):
    def f(self): pass
    def f(self): pass
class Augmented(A):
    f += 1
class Missing(External): pass
class Diamond(B, C): pass
class Dynamic(base()): pass
class X(Y): pass
class Y(X): pass
""")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_uses.py").write_text(
        "from library import A\nclass NotCounted(A): pass\n"
    )
    return Lens(tmp_path, legacy_locations=True)


def test_voting_stops_at_first_concrete_method_and_excludes_test_classes(lens):
    assert count(lens, "f") == {"library.A.f": 3, "library.E.f": 2}
    assert origin(lens, "library.D", "f") == "library.E.f"
    assert origin(lens, "library.C", "f") == "library.A.f"


@pytest.mark.parametrize(
    "name", ["Shadow", "Duplicate", "Augmented", "Missing", "Diamond", "Dynamic", "X", "Y"]
)
def test_no_votes_for_uncertain_or_blocked_paths(lens, name):
    assert origin(lens, "library." + name, "f") is None


def test_annotation_can_shadow_a_method_and_is_rejected_in_masked_inputs(tmp_path):
    node = ast.parse("f: object").body[0]
    assert defined(node, "f")
    (tmp_path / "module.py").write_text("f: object")
    with pytest.raises(ValueError, match="Annotation present"):
        Lens(tmp_path)


def test_only_first_equal_score_band_can_change():
    names = ["x", "y", "z"]
    assert choose(names, [4, 4, 3], {"y": 3, "z": 1000}) == dict(
        rank=2, top=2, selected="y", support=[0, 3, 1000]
    )
    assert choose(names, [4, 4, 3], {"x": 3, "y": 3, "z": 1000})["selected"] == "x"
    assert choose(names, [4, 3, 3], {"y": 500})["selected"] == "x"


@pytest.mark.parametrize(("names", "weights"), [([], []), (["a", "a"], [2, 1]), (["a", "b"], [2])])
def test_malformed_menu(names, weights):
    with pytest.raises(ValueError):
        choose(names, weights, {})


def test_score_order_and_vote_type_rejected():
    for values, votes in (
        ([2, 3], {}),
        ([True, 0], {}),
        ([1, 1], {"x": -1}),
        ([1, 1], {"x": True}),
    ):
        with pytest.raises(AssertionError):
            choose(["x", "y"], values, votes)


def test_ordered_receipt_requires_exact_shields_and_weights():
    raw = dict(key="k", names=["x", "y"], weights=[2, 2], protected=False)
    inventory = dict(uid=23, source="src", offers=[raw])
    decision = dict(key="k", **choose(raw["names"], raw["weights"], {"y": 3}))
    order = receipt(inventory, [decision])
    old = dict(key="k", static="x", model="y", protected=False)
    control = dict(source="src", offers=[old])
    item = dict(old, candidates=raw["names"], weights=raw["weights"])
    assert verify_input(23, inventory, order, control, [item])["k"]["rank"] == 2
    for bad in (
        dict(item, protected=True),
        dict(item, weights=[1, 1]),
        dict(item, candidates=["y", "x"]),
    ):
        with pytest.raises(AssertionError):
            verify_input(23, inventory, order, control, [bad])
    with pytest.raises(AssertionError):
        verify_input(
            23, inventory, receipt(inventory, [dict(decision, selected="x")]), control, [item]
        )


def example(uid, family, model, exact):
    return dict(
        uid=uid,
        family=family,
        multi=True,
        tied=True,
        changed=True,
        choices=dict(inheritance="x", model=model),
        evidence=dict(exact=exact),
    )


def test_transfer_excludes_only_motivating_examples_when_requested():
    rows = [
        example(23, True, "x", ["x"]),
        example(23, False, None, ["x"]),
        example(46, False, "z", ["z"]),
    ]
    assert subsets(rows, "outside_Arrow", "multi") == rows[-1:]
    assert subsets(rows, "outside_description", "multi") == rows[1:]
    v = compare(rows, "exact", "model", "inheritance")
    assert (v["gained"], v["lost"], v["net"], v["agreement"]) == (1, 1, 0, 1)
    assert v["left_selected"] == 2 and v["right_selected"] == 3


def test_different_raw_coverage_cannot_count_as_a_closed_improvement():
    row = dict(
        exports=3,
        hits=1,
        observed=2,
        unwitnessed=2,
        added=0,
        removed=0,
        new_hits=0,
        lost_hits=0,
        new_unwitnessed=0,
        removed_unwitnessed=0,
        exact_hits=1,
        exact_hit_add=0,
        exact_hit_drop=0,
        exact_add=0,
        exact_drop=0,
        width_sum=2,
        sites=2,
        narrow_sites=2,
        typed=7,
        closed_typed=3,
        typed_width_sum=9,
    )
    validate_metrics(row, row)
    with pytest.raises(AssertionError):
        validate_metrics(dict(row, closed_typed=8), row)
    with pytest.raises(AssertionError):
        validate_metrics(dict(row, exact_hits=2), row)


def test_reused_result_has_no_speed_observation():
    proof = {k: "a" * 64 for k in ("accepted", "raw", "edges", "types", "receiver")}
    row = dict(
        arm="inheritance",
        receipt=proof,
        reuse=True,
        requests=12,
        source_accepted=1,
        accepted=1,
        global_exhausted=0,
        unsettled=0,
        coarse=1,
        plain=0,
        refused=0,
        wall_s=None,
        solver_s=None,
        cpu_ns=None,
    )
    validate_run(23, row, proof)
    for key in ("wall_s", "solver_s", "cpu_ns"):
        with pytest.raises(AssertionError):
            validate_run(23, dict(row, **{key: 2}), proof)
