"""Guard the exploratory family protocol, order reversal, and refusal rules."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts.s3 import agile_family as q


def test_lock_and_masks():
    path = q.meter.PUB / "scale3_agile_family.json"
    spec = q.meter.read(path)
    assert q.p.sha(Path(q.__file__).read_bytes()) == spec["producer"]
    assert q.p.sha((q.meter.PUB / q.DOC).read_bytes()) == spec["protocol"]
    assert q.p.sha(Path(q.base.__file__).read_bytes()) == spec["source_reader"]
    assert q.p.sha(q.SYSTEM.encode()) == spec["system"]
    assert tuple(r["uid"] for r in spec["sources"]) == q.PANEL["family"]
    assert set(q.PANEL["family"]) | set(q.PANEL["familytail"]) == set(q.meter.bank.UIDS)
    assert not set(q.PANEL["family"]) & set(q.PANEL["familytail"])
    assert sum(r["rows"] for r in spec["sources"]) == 618
    assert sum(r["enumeration"]["class_attempts"] for r in spec["sources"]) == 3402
    assert len(spec["requests"]) == len({a["request"] for a in spec["requests"]}) == 60
    assert sum(r["size"] for r in spec["requests"] if r["reverse"]) == 143
    assert all(v["budget"] == q.cap(v["size"]) for v in spec["requests"])


def test_parsing():
    assert q.parse('{"picks":[]}', 2) == []
    assert q.parse('{"picks":["C2","C1"]}', 3) == ["C2", "C1"]
    assert q.parse('{"picks":["C2","C1"]}', 2) is None


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "[]",
        '{"picks":[], "picks":[]}',
        '{"picks":["C1","C1"]}',
        '{"picks":["C0"]}',
        '{"picks":["C4"]}',
        '{"picks":["C01"]}',
        '{"picks":[1]}',
        '{"picks":[{}]}',
        '{"picks":[],"answer":true}',
    ],
)
def test_invalid_selection(bad):
    assert q.parse(bad, 3) is None


def test_order_control_without_ranking_signals():
    def choice(n):
        return dict(
            cls=f"lib.A{n}",
            target=f"lib.A{n}.go",
            aliases=0,
            support=n,
            source_calls=4 - n,
            examples=1,
        )

    row = dict(
        uid=6,
        group="unit",
        choices=[choice(i) for i in range(1, 4)],
        static="lib.A2",
        packing="fixed",
        operator="self",
    )
    cards = [dict(receiver=t["cls"], method=t["target"]) for t in q.ranked(row, "hash")]
    inputs = []
    for rev in (False, True):
        job, meta = q.packaged("family", row, dict(candidates=cards), rev)
        options = json.loads(job["messages"][1]["content"])["candidates"]
        assert [z["id"] for z in options] == ["C1", "C2", "C3"]
        assert all(set(z) == {"receiver", "method", "id"} for z in options)
        inputs.append([z["receiver"] for z in options])
        assert meta["reverse"] == rev
    assert inputs[0] == inputs[1][::-1]
    assert q.ranked(row, "source")[0]["cls"] == "lib.A1"
    assert q.ranked(row, "native")[0]["cls"] == "lib.A2"
    assert q.ranked(row, "original")[0]["cls"] == "lib.A2"
