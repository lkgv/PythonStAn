"""An offline chart may expose only the requested public measures."""

import json
import re

import pytest
from scripts.s3.s6d23_review import common as c, dashboard, derive, exposure
from tests.unit.scripts.test_s6d23_derived import example

STAMP = "2" * 64


def test_html_repeats_only_count_columns(monkeypatch):
    _, tables, stress = example(monkeypatch)
    outputs = derive.outputs(tables, stress)
    for r in tables["counts"].values():
        r["unsuitable_private_text"] = "private input omitted"
    document = dashboard.render(tables, outputs, STAMP).decode("utf-8")
    assert "private input omitted" not in document
    assert "default-src 'none'" in document
    assert "https://" not in document and "http://" not in document
    (encoded,) = re.findall(r'<script id="counts" type="application/json">(.+?)</script>', document)
    decoded = json.loads(encoded)
    assert decoded["arms"] == list(c.ARMS)
    assert [r["uid"] for r in decoded["projects"]] == list(c.UIDS)
    assert decoded["manifest"] == STAMP
    for mode in c.MODES:
        panel = decoded["modes"][mode]
        assert len(panel["cells"]) == 10
        assert len(panel["all_files"]) == (12 if mode == "full" else 0)
        assert len(panel["stress"]) == len(exposure.FORMS) * len(exposure.GROUPS)
        assert not panel["gates"]["joint"] and not panel["gates"]["all_pass"]
        for arm in c.ARMS:
            item = panel["cells"]["pooled"][arm]
            assert item["exported_hits"] == 9 and item["witnessed_pct"] == "25.000000"
            if arm != "L":
                assert item["joint_gain"] == 0 and item["exported_loss"] == 0


def test_html_does_not_report_an_unmatched_gain(monkeypatch):
    _, tables, stress = example(monkeypatch)
    outputs = derive.outputs(tables, stress)
    outputs["contrasts"][3]["joint_gain"] += 1
    with pytest.raises(AssertionError):
        dashboard.payload(tables, outputs, STAMP)


def test_numeric_commitment_and_safe_json(monkeypatch):
    _, tables, stress = example(monkeypatch)
    outputs = derive.outputs(tables, stress)
    with pytest.raises(AssertionError):
        dashboard.render(tables, outputs, "a")
    # Even the one serialized label in this test cannot close the inert JSON block.
    monkeypatch.setitem(derive.NAMES, c.UIDS[0], "</script><script id='label'>")
    page = dashboard.render(tables, outputs, STAMP)
    assert b"<script id='label'>" not in page
    assert page.count(b"</script>") == 2
