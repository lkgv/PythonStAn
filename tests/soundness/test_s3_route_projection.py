"""Synthetic controls for live and historical return-path diagnostics."""

import json

import pytest
from scripts.s3 import routes
from scripts.v31.fp_domain import digest

HANDLED = "    try:\n        return load()\n    except LookupError:\n        pass\n"


def _record(graph):
    return dict(
        uid=0,
        source="example.py",
        module="example",
        scope="probe",
        references=[],
        graph=graph,
        checksum=digest(graph),
    )


def _graphs(tmp_path, body):
    path = tmp_path / "example.py"
    path.write_text("def probe():\n" + body)
    current = routes.module_graph(path, "example", "probe")
    old = routes.module_graph(path, "example", "probe", historical=True)
    return current, old


@pytest.mark.parametrize(
    ("body", "ordinary", "handled", "all_edges"),
    (
        (HANDLED, False, True, True),
        ("    with ignore():\n        return load()\n", False, True, True),
        ("    yield item\n", False, False, True),
        ("    yield item\n    return 1\n", False, False, False),
        ("    return load()\n", False, False, False),
        ("    raise LookupError\n", False, False, False),
        ("    if condition:\n        return 1\n", True, False, True),
    ),
)
def test_current_and_historical_projection(tmp_path, body, ordinary, handled, all_edges):
    current, old = _graphs(tmp_path, body)
    assert old["projector_normal"] is ordinary
    assert current["projector_all_channels"] is all_edges
    assert set(old) - set(current) == {"projector_normal"}
    assert set(current) - set(old) == {"projector_all_channels"}
    assert all(old[k] == current[k] for k in old.keys() & current.keys())
    reports = []
    for graph in (current, old):
        result = routes.explain(json.loads(json.dumps(_record(graph))))
        assert result.pop("graph") == digest(graph)
        assert result["via_normal"] is ordinary
        assert result["via_handled"] is handled
        reports.append(result)
    assert reports[0] == reports[1]


def test_graph_schema_and_projector_result_checked_even_after_rehash(tmp_path):
    current, old = _graphs(tmp_path, HANDLED)
    for graph in (
        dict(current, projector_all_channels=False),
        dict(old, projector_normal=True),
        dict(old, projector_normal=0),
        dict(current, projector_normal=False),
        {key: old[key] for key in old if key != "projector_normal"},
    ):
        with pytest.raises(AssertionError):
            routes.explain(_record(graph))


def test_loop_only_is_distinct_from_exception_rejoin():
    graph = dict(
        entry=0,
        normal=2,
        uncaught=3,
        nodes=[
            [0, "", 0, False, [[1, "Norm"]]],
            [1, "", 0, False, [[0, "Norm"], [2, "LoopBack"]]],
            [2, "", 0, False, []],
            [3, "", 0, False, []],
        ],
    )
    for flag in (dict(projector_normal=False), dict(projector_all_channels=True)):
        report = routes.explain(_record(graph | flag))
        assert not report["via_normal"] and report["via_normal_loop"]
        assert not report["via_handled"] and report["shortest_steps"] == 2


def test_uncaught_is_a_barrier_even_with_a_synthetic_outgoing_edge():
    graph = dict(
        entry=0,
        normal=2,
        uncaught=1,
        projector_all_channels=False,
        nodes=[
            [0, "", 0, False, [[1, "Exc"]]],
            [1, "", 0, False, [[2, "Norm"]]],
            [2, "", 0, False, []],
        ],
    )
    assert routes.explain(_record(graph))["shortest_steps"] is None
