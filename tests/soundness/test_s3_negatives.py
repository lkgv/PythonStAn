"""Check reason bookkeeping with open, synthetically named and external uses."""
from __future__ import annotations

import pytest

from scripts.s3 import negative_segments as neg, safety


def sample():
    prefix = "mod.f.<locals>."
    old = {prefix+"a": neg.NO, prefix+"b": neg.MAY, prefix+"$tmp_listcomp": neg.YES,
           "mod._special": neg.NO, "mod.__len__": neg.NO, "mod.visible": neg.NO}
    withdrawn = {prefix+"a": "function value read", "mod.__len__": "implicit Python protocol",
                 "mod.visible": "possible predecessor mod.f"}
    after = {q: neg.MAY if q in withdrawn else val for q, val in old.items()}
    return dict(uid=6, verify_negatives=True, reach=dict(before=old, after=after, withdrawn=withdrawn))


def test_partition_counts_do_not_mix_generated_and_named_scopes():
    data = sample()
    details = dict(safety.withdrawal(data), classes=neg.partition(data))
    result = {r["segment"]: r for r in neg.breakdown(details)}
    assert result["nested_named"]["reads"] == result["nested_named"]["withheld"] == 1
    assert result["nested_named"]["raw"] == 1 and result["nested_named"]["definitions"] == 2
    assert result["nested_generated"]["reachable"] == 1
    assert result["top_private_name"]["retained"] == 1
    assert result["other"]["predecessor"] == result["other"]["protocol"] == 1
    assert sum(r["retained"] for r in result.values()) == 1


def test_lost_withdrawal_is_detected():
    data = sample()
    details = dict(safety.withdrawal(data), classes=neg.partition(data))
    details["classes"]["nested_named"]["reasons"].clear()
    with pytest.raises(AssertionError):
        list(neg.breakdown(details))
