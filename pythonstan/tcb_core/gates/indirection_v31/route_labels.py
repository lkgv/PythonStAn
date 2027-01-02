"""Canonical names for compiler-private operands in a replayable proof."""

from __future__ import annotations

import re

# Only these operand fields refer to generated temporaries. Table indices
# are literal text and must retain their entire spelling, including '$'.
_INDEXED = frozenset(("lookup", "register", "write"))
_OPERANDS = frozenset(("table", "bound-read", "alias", "copy"))
_NAME = re.compile(r"\$(ir|tmp|block)_([0-9]+)")


def stable(steps):
    local = {}
    for operation, scope, kind, position, raw in steps:
        if operation in _INDEXED:
            name, sep, key = raw.partition("[")
        elif operation in _OPERANDS:
            name = raw
            sep = key = ""
        else:
            yield operation, scope, kind, position, raw
            continue
        parent, dot, leaf = name.rpartition(".")
        match = _NAME.fullmatch(leaf)
        if match:
            # Generated names may be local to a lexical function. Distinct
            # operands must stay distinct, and repeat uses share one number.
            owner = parent if dot else scope
            identity = owner, leaf
            number = local.setdefault(identity, len(local))
            raw = f"{parent}{dot}$local_{match[1]}_{number}{sep}{key}"
        yield operation, scope, kind, position, raw
