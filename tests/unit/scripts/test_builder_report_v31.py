"""Integrity of the alternating, construction-only paired time study."""

from copy import deepcopy

import pytest
from scripts.v31.construction_report import DEV, FILES, VERSIONS, fingerprint, summarize, verify


def synthetic():
    receipts = {str(uid): {"uid": uid} for uid in DEV}
    rows = []
    for idx, uid in enumerate(DEV):
        for block in range(3):
            for n, label in enumerate(VERSIONS):
                duration = (2 - n) * [9, 2, 1][block] * 10**9
                row = dict(
                    uid=uid,
                    arm=label,
                    block=block,
                    order=(idx + block + n) % 2,
                    publication=fingerprint(receipts[str(uid)]),
                    code=dict(
                        fixed="00" * 32, changed={f: "0" + str(n) + "ab" * 31 for f in FILES}
                    ),
                )
                for axis in ("cpu", "wall"):
                    row.update(
                        {
                            f"{axis}_{k}_ns": v
                            for k, v in zip(
                                ("front", "roots", "builder", "total"),
                                (47, 11, duration, duration + 58),
                                strict=True,
                            )
                        }
                    )
                rows.append(row)
    return rows, receipts


def test_sum_of_medians_not_means():
    rows, rec = synthetic()
    verify(rows, rec)
    study = summarize(rows[::-1], "cpu", "builder")
    assert len(study) == len(DEV) + 1
    assert (study[0]["original_s"], study[0]["snapshot_s"]) == (4, 2)
    assert study[-1] == dict(
        project="Dev-6",
        clock="cpu",
        stage="builder",
        original_s=24,
        snapshot_s=12,
        saved_s=12,
        speedup=2,
        saved_pct=50,
    )


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "mixed_code",
        "unrelated",
        "wrong_order",
        "wrong_output",
        "bad_clock",
        "wrong_edition",
        "non_integer",
    ],
)
def test_reject_broken_study(change):
    rows, rec = synthetic()
    x = rows[0]
    if change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows[1] = deepcopy(x)
    elif change == "mixed_code":
        x["code"]["changed"][FILES[0]] = "23" * 32
    elif change == "unrelated":
        x["code"]["fixed"] = "12" * 32
    elif change == "wrong_order":
        x["order"] = 1
    elif change == "wrong_output":
        x["publication"] = rows[-1]["publication"]
    elif change == "bad_clock":
        x["wall_total_ns"] += 1
    elif change == "wrong_edition":
        for r in rows:
            r["code"]["changed"][FILES[0]] = "24" * 32
    elif change == "non_integer":
        x["cpu_front_ns"] = 47.0
    with pytest.raises(AssertionError):
        verify(rows, rec)
