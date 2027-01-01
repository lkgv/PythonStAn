"""Release validation of hashes, limits and staged conditional queries."""

from collections import Counter
from pathlib import Path

from scripts.s3 import agile_frontier as f, agile_frontier_votes as v, agile_routing as r


def test_scope_and_version_boundary():
    plan = v.read(v.SPEC)
    assert plan["series"] == f.NAME and plan["salt"] == f.SALT
    assert plan["protocol"] == v.p.sha((v.m.PUB / f.DOC).read_bytes())
    assert plan["model"] == v.p.MODEL and plan["kit"] == v.p.DIGEST
    assert plan["producers"] == f.producers()
    assert plan["system"] == f.p.sha(f.SYSTEM.encode())
    assert plan["controls"] == v.p.sha(Path(r.__file__).read_bytes())
    assert plan["previous"] == v.m.C_BILL
    assert plan["transport"] == v.p.sha(Path(v.m.__file__).read_bytes())
    assert plan["limit"] == 32768
    assert tuple(s["uid"] for s in plan["sources"]) == v.m.bank.UIDS
    for s in plan["sources"]:
        assert s["raw"] >= s["retained"] > 0 and s["choices"] >= s["retained"]
        assert set(s["before"]) == {"all", "local", "primary", "old", "extra"}
        work = s["bill"]["search"]
        assert sum(n for k, n in work.items() if k.endswith("_checks")) >= s["choices"]
        assert s["bill"]["cpu"] > 0 and s["bill"]["setup"] > 0


def test_panel_caps_and_no_responses():
    plan = v.read(v.SPEC)
    rows = plan["requests"]
    assert set(s["uid"] for s in rows) <= set(v.m.bank.UIDS)
    assert len(rows) == len({s["group"] for s in rows}) == len({s["request"] for s in rows}) > 0
    assert Counter(s["shape"] for s in rows) <= Counter(f.QUOTA)
    for s in rows:
        assert set(s) == {
            "uid",
            "group",
            "shape",
            "size",
            "budget",
            "commitment",
            "characters",
            "request",
            "hold",
        }
        assert 0 < s["hold"] <= v.p.cost(0, v.m.MAX_PAYLOAD + 4096, v.m.MAX_OUT)
        assert s["size"] >= 1 and s["budget"] == min(s["size"], 2)
        assert all(len(s[k]) == 64 for k in ("request", "commitment"))
