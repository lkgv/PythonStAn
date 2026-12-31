"""Expression-level support must remain narrower than caller and line overlap."""
import json
from pathlib import Path

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from scripts.v31.fp_dev_alignment import endpoints
from scripts.v31.fp_dev_menu import FILE, check, stats, validate
from scripts.v31.site_alignment import resolve_spans


def test_call_chains_map_end_columns(tmp_path: Path):
    name = tmp_path / "unit.py"
    name.write_text("def target(x):\n    return x.run().finish()\n")
    mask = Lens(tmp_path)
    spans, shape = resolve_spans(tmp_path, tmp_path, lens=mask)
    assert shape["unmapped_modules"] == 0
    assert len(spans) == 2
    assert len({r[0][3] for r in spans.values()}) == 2
    assert len({r[0][2] for r in spans.values()}) == 1
    assert not any(r[1] for r in spans.values())


def test_same_line_and_same_caller_are_insufficient():
    a = {"run": {("a", 3, (3, 3, 4, 10)), ("b", 3, (3, 3, 4, 15))}}
    b = {"run": {("a", 3, (3, 3, 4, 10)), ("c", 3, (3, 3, 4, 15))}}
    assert endpoints([a, b], "run", (3, 3, 4, 10))["targets"] == ["a"]
    misses = endpoints([a, b], "run", (3, 3, 4, 15))
    assert misses["line_matches"] == 1 and not misses["targets"]
    assert misses["either"] == ["b", "c"]


@pytest.fixture(scope="module")
def panel():
    return json.loads(FILE.read_text())


def test_replay_and_fail_closed(panel):
    check(panel)
    first, *rest = panel
    with pytest.raises(AssertionError):
        validate([dict(first, display="unknown"), *rest])
    with pytest.raises(AssertionError):
        validate([*rest, rest[0]])


def test_abstention_stays_in_the_wrong_first_denominator(panel):
    row = dict(panel[0], picked=[], targets=["b"], choices=["a", "b"],
               first="a", static="b", display="a", decision="active abstention")
    verdict = stats(row, "targets")
    assert verdict["active"] == verdict["first_miss"] == verdict["lost"] == 1
    assert not verdict["nonempty"] and not verdict["first_miss_answered"]
    assert not verdict["learned_set"]


def test_target_set_does_not_raise_top_one(panel):
    row = dict(panel[0], picked=["a", "b"], targets=["b", "c"], choices=["a", "b"],
               first="a", static="a", display="a")
    verdict = stats(row, "targets")
    assert verdict["hits"] == verdict["extra"] == 1
    assert not verdict["learned_first"] and verdict["learned_set"]
    assert not verdict["group_recalled"] and verdict["gained"]
