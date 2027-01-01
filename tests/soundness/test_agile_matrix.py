"""The planning graph and observed development results have separate units."""

import csv
import json
import re
from collections import Counter

import pytest
from scripts.s3 import agile_matrix as m


def evidence(name):
    with (m.PUBLIC / f"scale3_agile_signals_{name}.csv").open(newline="") as f:
        return list(csv.DictReader(f))


def test_design():
    paths = m.source()
    assert len(m.ready(paths, [])) == 16
    assert len(m.TRACKS) == 12
    assert len(paths) == 72
    assert Counter(r["stage"] for r in paths) == dict(native=9, library=8, audit=14, replay=41)
    assert m.verify() == "2db24393e4dc6c32e915e21f439a76c5ecf78863345d1ea02578072e88516b48"
    cells = list(m.cells(paths))
    assert len(cells) == len({r["cell"] for r in cells}) == 648
    assert {r["status"] for r in cells} == {"design"}
    assert {r["project"] for r in cells} == {6, 15, 17, 23, 28, 39, 40, 41, 46}
    assert len(list(m.portfolio(paths))) == 72
    assert "R02" in [r["id"] for r in m.ready(paths, ["R01"])]
    with pytest.raises(ValueError):
        m.ready(paths, ["R05"])
    with pytest.raises(ValueError):
        m.ready(paths, ["UNSEAL"])


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("id", "R99"),
        ("id", "P01"),
        ("depends", "R01"),
        ("depends", "R02"),
        ("depends", "R99"),
        ("depends", "I06"),
        ("stage", "formal"),
        ("priority", "0"),
        ("primary", "new"),
        ("wave", "5"),
        ("control", "=1+1"),
    ],
)
def test_corruptions(key, value):
    paths = m.source()
    paths[0][key] = value
    with pytest.raises(ValueError):
        m.check(paths)


def test_html():
    markup = m.html()
    data = re.search(r'<script type="application/json" id="data">(.+?)</script>', markup)
    assert data and json.loads(data.group(1)) == list(m.portfolio(m.source()))
    assert "__DATA__" not in markup and "innerHTML" not in markup
    assert "https://" not in markup and "http://" not in markup


def test_replay():
    rows = evidence("replay")
    assert len(rows) == 72
    c = {(int(r["uid"]), r["policy"]): r for r in rows}
    assert len(c) == 72
    for uid in m.PROJECTS:
        arms = [c[uid, k] for k in ("matched", "static", "allocate", "guided")]
        for col in ("base", "denominator", "links", "baseline", "offers", "scoring"):
            assert len({t[col] for t in arms}) == 1
        for t in [x for x in rows if int(x["uid"]) == uid]:
            assert int(t["hits"]) + int(t["guided_only"]) - int(t["control_only"]) == int(
                arms[-1]["hits"]
            )
    assert sum(int(c[uid, "guided"]["base"]) for uid in m.PROJECTS) == 4028
    assert sum(int(c[uid, "guided"]["denominator"]) for uid in m.PROJECTS) == 6716
    for k, hits, new, only, other in (
        ("guided", 1401, 3100, 0, 0),
        ("matched", 1326, 3182, 102, 27),
        ("static", 1396, 3097, 7, 2),
        ("allocate", 1386, 3111, 18, 3),
    ):
        assert [
            sum(int(c[uid, k][v]) for uid in m.PROJECTS)
            for v in ("offers", "hits", "extra", "guided_only", "control_only")
        ] == [4206, hits, new, only, other]
    diffs = [int(c[u, "guided"]["hits"]) - int(c[u, "matched"]["hits"]) for u in m.PROJECTS]
    assert len([d for d in diffs if d > 0]) == 7 and min(diffs) == 0
    assert sum(diffs) - max(diffs) == 32


def test_native():
    runs = evidence("native")
    work = evidence("work")
    assert len(runs) == len(work) == 10
    panel = {(int(a["uid"]), a["mode"], a["policy"]): a for a in runs}
    assert len(panel) == 10
    for a, w in zip(runs, work, strict=True):
        assert a["run"] == w["run"]
        assert not any(int(a[k]) for k in ("raw_flags", "residual", "dead", "false_silences"))
        assert int(a["accepted"]) + int(a["refused"]) == int(a["first"]) + int(a["second"])
        assert int(a["first"]) + int(a["second"]) == int(w["property_candidates_attempted"])
        assert int(w["total"]) == sum(
            int(w[k])
            for k in ("property_candidates_attempted", "registry_attempt", "direct_attempts")
        )
        assert int(a["owners"]) == sum(json.loads(w["owners"]).values())
        g = panel[int(a["uid"]), a["mode"], "L"]
        assert a["inputs"] == g["inputs"]
        for k in ("joint", "exported", "exact"):
            assert int(a[k + "_hits"]) + int(a[k + "_guided_only"]) == int(g[k + "_hits"])
            assert int(a[k + "_other_only"]) == 0
            if a["policy"] == "Scan":
                assert a[k + "_ids"] == g[k + "_ids"]
    for k, pairs in [("joint", 19), ("exact", 19), ("exported", 2)]:
        assert sum(int(panel[u, "full", "-V"][k + "_guided_only"]) for u in (23, 39, 41)) == pairs
    assert [int(x["total"]) for x in work[:3]] == [112, 411, 7821]
    assert [int(r["accepted"]) for r in runs[:5]] == [0, 87, 87, 0, 0]


def test_local_links():
    doc = m.PUBLIC / "SCALE3_AGILE_RESEARCH_ROADMAP.md"
    for url in re.findall(r"\]\(([^ )]+)\)", doc.read_text()):
        if not url.startswith("https://"):
            path = (doc.parent / url).resolve()
            assert path.is_relative_to(m.ROOT) and path.is_file()
