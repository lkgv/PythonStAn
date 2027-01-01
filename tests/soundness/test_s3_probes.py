"""Checks for exception return diagnostics and process-level accounting."""
from __future__ import annotations

import pytest

from scripts.s3 import clocks, routes
from scripts.v31.fp_domain import digest


def record(tmp_path, code):
    source = tmp_path / "example.py"
    source.write_text(code)
    graph = routes.module_graph(source, "example", "probe")
    return dict(uid=6, source="example.py", module="example", scope="probe", graph=graph, references=[],
                checksum=digest(graph))


@pytest.mark.parametrize("body", (
    "    try:\n        return load()\n    except LookupError:\n        pass\n",
    "    with ignore():\n        return load()\n",
))
def test_exception_path_can_end_in_normal_exit(tmp_path, body):
    rec = record(tmp_path, "def probe():\n" + body)
    x = routes.explain(rec)
    assert not x["via_normal"] and x["via_handled"] and x["shortest_steps"] > 1


@pytest.mark.parametrize("body", (
    "    return load()\n",
    "    try:\n        return load()\n    except Exception:\n        return 1\n",
    "    try:\n        return load()\n    except Exception:\n        raise\n",
))
def test_uncaught_exception_or_explicit_exit_does_not_add_a_return(tmp_path, body):
    graph = record(tmp_path, "def probe():\n" + body)["graph"]
    assert routes.trace(graph, routes.REJOIN) is None


def test_simple_fallthrough_needs_no_exception_and_tampering_is_detected(tmp_path):
    rec = record(tmp_path, "def probe():\n    if condition:\n        return 1\n")
    x = routes.explain(rec)
    assert x["via_normal"] and not x["via_handled"]
    rec["graph"]["entry"] = -101
    with pytest.raises(AssertionError):
        routes.explain(rec)


def clocks_fixture():
    row = dict(uid=6, mode="full", label="L", k=200, receipt="abc",
               measures=dict(elapsed=3, solver=1, cpu=2, total=4))
    meter = dict(cpu_ns=[10**9, 2*10**9, 4*10**9], wall_s=[3, 4, 7], file_sha256="def", attempts=[])
    wrapper = dict(label="6:full:L:200", user=3.5, system=0.7, max_rss_kb=120, status=0, start=8, finish=18,
                   wall_s=10, sha256="def")
    return row, meter, wrapper


def test_cpu_measurements_for_different_stages_are_not_additive():
    row, meter, wrapper = clocks_fixture()
    result = clocks.breakdown(row, meter)
    assert result["os_user_s"] is None and result["os_wall_s"] is None
    assert result["other_cpu_ns"] == 2*10**9
    assert result["solver_external_cpu_ns"] == 3*10**9
    meter["attempts"] = [dict(wrapper, status=1, sha256=None, start=0, finish=4, wall_s=4), wrapper]
    result = clocks.breakdown(row, meter)
    assert result["aborted_launches"] == 1 and result["aborted_cpu_s"] == 4.2
    assert result["peak_rss_kib"] == 120 and result["os_wall_s"] == 10


@pytest.mark.parametrize("fault", ("negative", "duplicate", "digest", "reversed", "duration", "id"))
def test_receipt_discrepancies_rejected(fault):
    row, meter, wrapper = clocks_fixture()
    meter["attempts"] = [wrapper]
    if fault == "negative":
        wrapper["user"] = -1
    if fault == "duplicate":
        meter["attempts"].append(dict(wrapper))
    if fault == "digest":
        wrapper["sha256"] = "stale"
    if fault == "reversed":
        meter["wall_s"].reverse()
    if fault == "duration":
        wrapper["wall_s"] += 1
    if fault == "id":
        wrapper["label"] = "6:full:-V:200"
    with pytest.raises(AssertionError):
        clocks.breakdown(row, meter)
