"""Check matched-count, per-site and unique-pair accounting against the public record."""

import pytest
from scripts.s3 import agile_family_results as r, agile_spending as bank


def sample():
    return r.check(r.read(r.output("family")))["groups"]


def test_paired_class_decisions():
    rows = sample()
    assert len(rows) == 30
    assert r.chance(rows) == {"pairs": 67.7353, "observed": 36.6223}
    result = {k: r.panel(rows, k)[0] for k in r.ARMS}
    assert {result[k]["picks"] for k in ("primary", *r.CONTROLS)} == {73}
    assert [result[k]["observed"] for k in r.ARMS] == [41, 34, 35, 34, 36, 41, 37, 66]
    assert [result[k]["new_hits"] for k in ("primary", "native")] == [39, 34]
    assert r.panel(rows, "primary", True)[0]["site_hits"] == 15
    assert r.panel(rows, "native", True)[0]["site_hits"] == 9
    counts = r.sensitivity(rows)
    assert counts["stable_sets"] == 21 and counts["paired_first"] == 25
    assert counts["available_wrong"] == counts["rescued"] == 6
    r.tables("family", False)


def test_decoder_cannot_consume_duplicate():
    data = r.read(r.output("family"))
    case = next(iter(data["groups"].values()))
    case["primary"] = [0, 0]
    with pytest.raises(AssertionError):
        r.check(data)


def test_journal_and_celery_protocol_are_consistent():
    receipt = bank.check(2)
    assert receipt["attempts"] == 156
    assert receipt["inclusive"] == "37.813432602"
    first, second = [r.read(r.spec(s)) for s in ("family", "familytail")]
    for field in (
        "producer",
        "source_reader",
        "transport",
        "enumerator",
        "protocol",
        "system",
        "limit",
        "salt",
        "kit",
    ):
        assert first[field] == second[field]
    assert len(second["requests"]) == 146
    assert {v["uid"] for v in first["sources"]}.isdisjoint(v["uid"] for v in second["sources"])
    assert sum(r["size"] for r in second["requests"] if r["reverse"]) == 185
    assert second["sources"][0]["enumeration"]["class_attempts"] == 2702
