"""Independent coverage and failure accounting must survive changes in capture scope."""

import json
from types import SimpleNamespace

import pytest
from scripts.v31.replay_type_witness import compress, expand
from scripts.v31.runtime_inclusion import compare, one, records_for, status
from scripts.v31.runtime_types import Capture
from scripts.v31.runtime_witness import by_site, calls, conditions, labels, read_capture, subset
from scripts.v31.type_fixtures import content
from scripts.v31.witness_checks import check_audit, evidence, validate_event, verify_failures


def trace(typ, kind="monitor"):
    return dict(
        uid=28,
        kind=kind,
        status=1,
        collected=2,
        outcomes={"call.passed": 1, "setup.passed": 2, "call.failed": 1},
        extras=[["call", "failed", "1" * 64]],
        types={
            "passed": [
                ["src.a", "f", 1, "x", typ, "start"],
                ["src.a", "f.<locals>.<listcomp>", 1, "ok", "builtins.bool", "suspend"],
            ],
            "failed": [["src.a", "f", 1, "x", "builtins.bytes", "start"]],
        },
        edges={
            "passed": [["src.a.f", 1, "src.b.s"], ["tests.t", 2, "src.a.f"]],
            "failed": [["src.a.f", 2, "src.c.t"]],
        },
    )


def test_phase_labels_do_not_confuse_failed_calls_or_suspend_with_return():
    r = trace("builtins.int")
    xs = labels(r, "passed")
    assert len(xs) == 2 and ("src.a", "f", "ok", "builtins.bool") in xs
    assert labels(r, "all") - xs == {("src.a", "f", "x", "builtins.bytes")}
    assert subset("Production", calls(r, "passed"), True) == {("a.f", "b.s")}
    assert calls(r, "all") - calls(r, "passed") == {("a.f", "c.t")}
    with pytest.raises(ValueError):
        labels(r, "setup")


@pytest.mark.parametrize("action", ["suspend", "start"])
def test_only_normal_return_can_prove_normal_exit(action):
    r = trace("T")
    r["types"]["passed"].append(["a", "f", 1, "<return>", "T", action])
    with pytest.raises(AssertionError):
        labels(r, "passed")


def examples():
    return list(
        conditions(
            28,
            [trace("builtins.int", "profile"), trace("builtins.str")],
            {("a.f", "b.s")},
            {("src.a", "f", "ok"): {"builtins.bool"}},
        )
    )


def test_intersection_is_on_the_runtime_label_and_site_together():
    rows = examples()
    idx = evidence(28, [r for r, _ in rows])
    assert idx["passed", "All", "both"]["sites"] == 1
    assert idx["passed", "All", "either"]["labels"] == 3
    assert idx["all", "All", "both"]["sites"] == 2
    assert idx["all", "Production", "either"]["shared_labels"] == 1


@pytest.mark.parametrize("column", ["labels", "sites", "shared_pairs", "returns", "pairs"])
def test_set_arithmetic_rejects_overcounts(column):
    rows = [r for r, _ in examples()]
    rows[2][column] += 5
    with pytest.raises(AssertionError):
        evidence(28, rows)


def test_wrong_outcome_cannot_erase_a_failure(tmp_path):
    r = trace("int")
    path = tmp_path / "file"
    path.write_text(json.dumps(r))
    assert read_capture(path, 28, "monitor") == r
    for k, v in (("status", 0), ("extras", []), ("uid", 15), ("collected", 1)):
        path.write_text(json.dumps({**r, k: v}))
        with pytest.raises(AssertionError):
            read_capture(path, 28, "monitor")


def test_disallow_capture_symlink(tmp_path):
    path = tmp_path / "file"
    path.write_text(json.dumps(trace("int")))
    link = tmp_path / "alias"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        read_capture(link, 28, "monitor")


def test_mismatch_is_only_an_error_for_covered_closed_coordinates():
    raw = {
        "types": [["a", "f", "x", ["builtins.int"], False], ["a", "f", "y", ["builtins.int"], True]]
    }
    records = records_for(raw)
    observed = by_site({("a", "f", v, "builtins.str") for v in ("x", "y", "z")})
    counts, bad, exits = one(None, records, {}, {}, observed)
    assert not exits and [i["site"] for i in bad] == [("a", "f", "x")]
    assert (counts["sites"], counts["covered"], counts["closed"], counts["open_misses"]) == (
        3,
        2,
        1,
        1,
    )
    check_audit(counts, dict(sites=3, returns=0))
    with pytest.raises(AssertionError):
        check_audit({**counts, "covered": 3}, dict(sites=3, returns=0))


def error():
    return dict(
        uid=15,
        family="native",
        arm="A",
        phase="passed",
        source="both",
        view="All",
        kind="inclusion",
        site=("a", "f", "x"),
        truth=["builtins.str"],
        missed=["builtins.str"],
        closed_pred=("builtins.int",),
    )


def test_undetected_is_distinct_from_proved_and_errors_stay_counted():
    a = error()
    site = a["site"]
    own = {site: (a["closed_pred"], False)}
    ix = {"native.A": own, "native.H": {}}
    failed = compare([a], ix)
    assert a["controls"]["native.H"]["status"] == "missing"
    assert status({site: ((), False)}, site) == "empty_closed"
    assert status({site: (("builtins.float",), True)}, site) == "open"
    validate_event(a)
    arms = {("native", "A"), ("native", "H")}
    rows = [{**a, "view": view, "violations": 1, "dead_exits": 0} for view in ("Production", "All")]
    verify_failures(rows, failed, arms)
    with pytest.raises(AssertionError):
        verify_failures(rows, failed + failed, arms)
    with pytest.raises(AssertionError):
        verify_failures(rows, [], arms)


def test_packed_receipts_are_bound_to_the_full_miss():
    rows = [error(), {**error(), "source": "either"}]
    record = compress(rows)
    assert len(record["payload"]) == 1 and expand(record) == rows
    next(iter(record["payload"].values()))["truth"] = ["builtins.int"]
    with pytest.raises(AssertionError):
        expand(record)


@pytest.mark.parametrize("key", ["../outside", "/absolute", ".git/config", "x/../../file"])
def test_no_writes_from_archive_paths(tmp_path, key):
    with pytest.raises(ValueError):
        content(tmp_path, key, None, b"x")


def test_digest_and_no_overwrite(tmp_path):
    with pytest.raises(ValueError):
        content(tmp_path, "a", "0" * 64, b"bad")
    content(tmp_path, "a", None, b"ok")
    with pytest.raises(FileExistsError):
        content(tmp_path, "a", None, b"overwrite")
    assert (tmp_path / "a").read_bytes() == b"ok"


def test_capture_includes_only_local_values_from_the_bound_thread():
    c = Capture()
    c.names = {"file": "a"}
    code = SimpleNamespace(co_filename="file", co_flags=2, co_qualname="f", co_firstlineno=1)
    frame = SimpleNamespace(f_code=code, f_locals={"nested.valid": 1, "x": []}, f_back=None)
    c.record(frame, "suspend", None)
    assert c.current == {("a", "f", 1, "x", "builtins.list", "suspend")}
    c.thread = -1
    c.record(frame, "return", None)
    assert len(c.current) == 1
