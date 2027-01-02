"""Synthetic checks of the S6D23 post-registration arithmetic and private-name screen."""

from __future__ import annotations

from fractions import Fraction

import pytest
from scripts.s3.s6d23_review import aggregate, common, lexical, matrix, sensitivity


def panel(hits=1, exported=2):
    return [
        dict(mode=m, uid=u, arm=a, labels=10, exported=exported, exported_hits=hits)
        for m, u, a in common.KEYS
    ]


def one(data, control="-V", endpoint="witnessed_share"):
    return sensitivity.one(sensitivity.lookup(data), "full", control, endpoint)


def test_ties_and_undefined_tails():
    totals, projects = sensitivity.compute(panel())
    assert len(totals) == 12 and len(projects) == 108
    assert all(r["wins"] == r["losses"] == 0 and r["ties"] == 9 for r in totals)
    assert all(r["tail_count"] == r["holm_count"] == r["equal_count"] == 512 for r in totals)
    assert all(r["omit_macro_pp"] == r["omit_micro_pp"] == 0 for r in projects)
    assert sensitivity.adjusted([None, 0, 1]) == [None, None, None]
    assert sensitivity.adjusted([4, 2, 4, 512]) == [12, 8, 12, 512]


def test_changed_export_weights_move_the_pooled_difference():
    rows = panel()
    for x in rows:
        if x["uid"] == 6:
            x["exported"], x["exported_hits"] = (10, 8) if x["arm"] == "L" else (5, 4)
        if x["uid"] == 15:
            x["exported"], x["exported_hits"] = (5, 1) if x["arm"] == "L" else (10, 2)
    counts, projects = one(rows)
    assert counts["ties"] == 9 and counts["within_pp"] == 0
    assert counts["micro_pp"] == counts["mix_pp"] == Fraction(300, 29)
    assert counts["equal_count"] == counts["tail_count"] == 256
    assert sum(r["mix_pp"] for r in projects) == counts["micro_pp"]
    other, projects = one(rows, endpoint="recall")
    assert other["tail_count"] == 512 and other["strict_count"] == 256
    assert other["mix_pp"] == 0
    omitted = {r["uid"]: r["omit_micro_pp"] for r in projects}
    assert omitted[6] == Fraction(-5, 4) and omitted[15] == 5


def test_macro_and_micro_can_reverse():
    rows = panel(5, 10)
    for r in rows:
        if r["uid"] == 6:
            r["exported"], r["exported_hits"] = (5, 4) if r["arm"] == "L" else (10, 7)
        if r["uid"] == 15:
            r["exported"], r["exported_hits"] = (10, 3) if r["arm"] == "L" else (5, 1)
    group, _ = one(rows)
    assert group["macro_pp"] == Fraction(20, 9) and group["micro_pp"] == Fraction(-20, 17)
    assert group["within_pp"] == Fraction(30, 17) and group["mix_pp"] == Fraction(-50, 17)


def test_missing_denominator_stays_missing():
    rows = panel()
    for r in rows:
        if r["arm"] == "L" and r["uid"] == 6:
            r.update(exported=0, exported_hits=0)
    group, _ = one(rows)
    assert group["paired"] == 8 and group["macro_pp"] is None and group["paired_macro_pp"] == 0
    assert group["mix_pp"] is None and group["defined_masks"] == 512
    for r in rows:
        if r["arm"] == "L":
            r.update(exported=0, exported_hits=0)
    group, _ = one(rows)
    assert group["defined_masks"] == 510 and group["tail_count"] is None
    assert group["micro_pp"] is None and group["macro_pp"] is None


def test_keep_builds_separate():
    rows = panel()
    for r in rows:
        if r["arm"] == "L":
            r.update(exported_hits=2 if r["mode"] == "full" else 0)
    totals, _ = sensitivity.compute(rows)
    assert all(r["tail_count"] == 2 and r["holm_count"] == 24 for r in totals)
    assert all((r["micro_pp"] > 0) == (r["mode"] == "full") for r in totals)
    with pytest.raises(AssertionError):
        sensitivity.compute([*rows, rows[0]])


def test_work_boundary_and_strict_improvement():
    huge = 10**36
    base = dict(labels=huge, exported=huge, exported_hits=huge - 1, joint_hits=2)
    counts = {a: dict(base) for a in common.ARMS}
    counts["L"].update(joint_hits=3, exported_hits=huge)
    safety = dict(real_errors=0, false_silences=0, real_closed=1, checked=1)
    work = {"L": dict(offered_total=4 * huge), "Scan": dict(offered_total=5 * huge)}
    assert aggregate.verdict(counts, safety, work)["all_pass"] == 1
    work["L"]["offered_total"] += 1
    failed = aggregate.verdict(counts, safety, work)
    assert failed["savings_pct"] == "20.000000" and failed["work"] == 0
    counts["P0"]["exported_hits"] = huge
    safety["real_errors"] = 1
    gate = aggregate.verdict(counts, safety, work)
    assert gate["closure"] == gate["work"] == gate["recall_P0"] == gate["witnessed_P0"] == 0


def test_equal_total_can_hide_churn():
    values = dict(labels=20, joint=15, joint_hits=12)
    diff = dict(
        metric="joint",
        gain=1,
        loss=1,
        common=11,
        more=2,
        less=2,
        extra_unwitnessed=1,
        fewer_unwitnessed=1,
    )
    matrix.pair_invariants(diff, values, values)
    with pytest.raises(AssertionError):
        matrix.pair_invariants(dict(diff, loss=0), values, values)
    rows = [dict(uid=i, gain=n) for i, n in enumerate((3, 5, 0, 5, 2))]
    result = aggregate.concentration(rows, "gain")
    assert result["gain_largest"] == 5 and result["gain_leaders"] == "1|3"
    assert result["gain_top3_pct"] == "86.666667"


def test_lexical_coverage_flags_the_raw_symbol_without_running_it(tmp_path):
    path = tmp_path / "pkg.py"
    path.write_text("""
raise RuntimeError
class Base:
    def call(self, __one=True):
        return self.__action(__one)
    def ok(self, __dunder__):
        pass
def helper():
    def nested(__flag):
        return __flag
""")
    table = lexical.Symbols()
    table.scan(tmp_path, {"pkg.py": common.sha(path)})
    assert {"name", "attribute", "formal"} <= table.risk("src.pkg.Base.call")
    assert not table.risk("pkg.Base.ok")
    assert "formal" in table.risk("pkg.helper.<locals>.nested")
    assert table.risk("pkg.missing") == {"missing"}
    path.write_text("pass")
    with pytest.raises(AssertionError):
        table.scan(tmp_path, {"pkg.py": "a" * 64})
