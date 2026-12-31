"""Prospective response normalization. A displayed signature grants no admission."""
from __future__ import annotations

from collections import Counter
from typing import Any

from pythonstan.untrusted_llm.fixpoint_prompts import compact, decode


def _rows(menu):
    return all(type(row) in (list, tuple) and len(row) >= 2
               and type(row[0]) is str and type(row[1]) is str for row in menu)


def _aliases(menu):
    counts = Counter(row[1] for row in menu)
    ids = {row[0] for row in menu}
    if len(ids) != len(menu):
        return {}
    return {text: token for token, text, *_ in menu
            if text and counts[text] == 1 and text not in ids
            and "(" in text and ")" in text and not text.endswith(("...", "…"))}


def exact_display(envelope: dict[str, Any], menu) -> tuple[dict[str, Any], int]:
    """Map unambiguous, untruncated display strings in the actual final prompt."""
    response = decode(envelope, ["target"])
    if response is None or type(response["target"]) is not list:
        return envelope, 0
    wanted = response["target"]
    if not 1 <= len(wanted) <= 3 or any(type(v) is not str for v in wanted):
        return envelope, 0
    if not _rows(menu):
        return envelope, 0
    aliases = _aliases(menu)
    amended = [aliases.get(v, v) for v in wanted]
    changed = sum(a != b for a, b in zip(wanted, amended, strict=True))
    if not changed:
        return envelope, 0
    return dict(envelope, content=compact({"target": amended})), changed
