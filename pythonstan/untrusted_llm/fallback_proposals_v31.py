"""One constrained repair of earlier tuple-width proposals and a static comparison."""

from __future__ import annotations

import ast
import json
from itertools import product

from pythonstan.frontend.semantic_index_v31 import members
from pythonstan.tcb_core.gates.tuple_results_v31 import Guard
from pythonstan.untrusted_llm.tuple_proposals_v31 import _unique, params, request

INSTRUCTION = """A previous width check did not establish a uniform result for a Python body.
Propose an alternative guaranteed under the given Boolean bindings.
On normal return, either the body returns the unchanged value of ONE input formal,
or it produces a tuple of one fixed width. There must be both kinds of exit.
All unbound inputs are arbitrary. A tuple width must be an integer from 1 through 32.
Do not assume any omitted Python default, type or immutable global.
Each outline lists actions in order. A tuple marker gives its length. A name
denotes a local. '?' means unknown, which may not be treated as a tuple.
A set action overwrites a local. A choice contains a test then its two branches.
A region can return early, repeat or fall through. Do not ignore early returns.
Conditions use Python and/or/not short circuiting. Raising exits are ignored.
Output only JSON with fields formal and width. Use null for both to abstain."""


def options(fn: ast.FunctionDef) -> tuple[tuple[str, int], ...]:
    """Enumeration without a path solver. First entry is the cheap baseline."""
    raw = list(members(fn))
    returned = {
        x.value.id for x in raw if isinstance(x, ast.Return) and isinstance(x.value, ast.Name)
    }
    names = [k for k in params(fn) if k in returned]
    widths = sorted(
        {
            len(x.elts)
            for x in raw
            if isinstance(x, ast.Tuple)
            and isinstance(x.ctx, ast.Load)
            and 0 < len(x.elts) <= 32
            and not any(isinstance(y, ast.Starred) for y in x.elts)
        }
    )
    return tuple(product(names, widths))


def repair(fn: ast.FunctionDef, label: str, when: Guard, guess: int | None) -> dict[str, object]:
    job = request(fn, label)
    messages = job["messages"]
    if not isinstance(messages, list):
        raise ValueError("Malformed original outline")
    original = json.loads(messages[-1]["content"])
    original.update(bindings=dict(when), previous_width=guess)
    return dict(
        label=label,
        thinking=False,
        max_tokens=1024,
        messages=[
            dict(role="system", content=INSTRUCTION),
            dict(
                role="user",
                content=json.dumps(
                    original, sort_keys=True, ensure_ascii=True, separators=(",", ":")
                ),
            ),
        ],
    )


def decode(content: str, names: tuple[str, ...]) -> tuple[str, int] | None:
    if type(content) is not str or len(content) > 2048:
        return None
    try:
        parsed = json.loads(content, object_pairs_hook=_unique)
    except (RecursionError, ValueError):
        return None
    if type(parsed) is not dict or set(parsed) != {"formal", "width"}:
        return None
    name, width = parsed["formal"], parsed["width"]
    if type(name) is not str or name not in names:
        return None
    if type(width) is not int or not 1 <= width <= 32:
        return None
    return name, width


def direct_widths(fn: ast.FunctionDef) -> tuple[int, ...]:
    """Stronger post hoc control. Ignore displays that are not directly returned."""
    return tuple(
        sorted(
            {
                len(r.value.elts)
                for r in members(fn)
                if isinstance(r, ast.Return)
                and isinstance(r.value, ast.Tuple)
                and 0 < len(r.value.elts) <= 32
                and not any(isinstance(k, ast.Starred) for k in r.value.elts)
            }
        )
    )
