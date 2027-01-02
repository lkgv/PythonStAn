"""Bridge deferred constructor proposals to conditional witness requests.

Only allocator and initializer calls can be projected. Class declarations are
never callable endpoints here. Fresh source replay is required for selection.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import need
from pythonstan.tcb_core.gates.indirection_v31.deferred_proof import check, verify
from pythonstan.tcb_core.gates.indirection_v31.delayed import Scanner
from pythonstan.tcb_core.gates.indirection_v31.p03_support import Step


class Candidate(NamedTuple):
    caller: str
    target: str
    span: tuple[int, int, int, int]
    statement: int
    family: str
    level: str
    path: tuple[Step, ...]
    gaps: tuple[str, ...]


class Projection(NamedTuple):
    rows: tuple[Candidate, ...]
    stats: Counter


_VARIABLE_STEPS = frozenset(
    {
        "alias",
        "copy",
        "operand",
        "positional-spread",
        "keyword-spread",
        "mapping-copy",
        "capture-actual",
        "consumer-object",
        "holder-result",
    }
)


def _stable_steps(path):
    """Alpha-rename generated variable labels only. Keep real text verbatim.

    IR temporary numbers share the global statement counter. Inserting an
    unrelated module changes those numbers while leaving all source spans
    and local dataflow unchanged. Preserve occurrence order and equality.
    """
    generated = {}
    for step in path:
        if step.operation in _VARIABLE_STEPS:
            owner, sep, leaf = step.symbol.rpartition(".")
            m = re.fullmatch(r"\$(ir|tmp|block)_([0-9]+)", leaf)
            if m:
                n = generated.setdefault(step.symbol, len(generated))
                step = Step(step.operation, step.site, f"{owner}{sep}$local_{m[1]}_{n}")
        yield step


def _project(records, counts, focus=None, *, allow_existential=True):
    """Private projection of receipts generated or replayed in this process."""
    counts = Counter(counts)
    counts["native_binds"] = counts["native_trials"]
    counts["rejected_arity"] = counts["contradictory_plans"]
    rows = []
    for row in records:
        if focus is not None and row.statement not in focus:
            continue
        counts["searched"] += 1
        if row.endpoint == "class":
            counts["class_endpoint"] += 1
            continue
        need(row.endpoint in ("allocator", "initializer"), "unsupported_target")
        conditional = "existential-arguments" in row.gaps
        if conditional and not allow_existential:
            counts["unresolved_arity"] += 1
            continue
        # A receiver-c3 receipt already identifies the exact declaration.
        # Collapse only a redundant step with identical site and symbol.
        decls = {(s.site, s.symbol) for s in row.path if s.operation == "receiver-c3"}
        path = tuple(
            s
            for s in row.path
            if not (s.operation == "declaration" and (s.site, s.symbol) in decls)
        )
        path = tuple(_stable_steps(path))
        bound = Step("bind", row.statement, row.target)
        if row.open_pos or row.open_kw:
            # The final allocator and initializer passed the same completed
            # argument packet through the native binder. Keep the conditional
            # marker, packet and gaps on the exact call where this occurred.
            need(
                conditional and Step("possible-bind", row.statement, row.target) in path,
                "missing_conditional_target",
            )
            need(
                any(x.operation == "argument-completion" and x.site == row.statement for x in path),
                "missing_completion",
            )
            path = (*path[:-1], bound, path[-1])
        else:
            need(bound in path, "missing_bound_target")
        if len(path) > 64:
            counts["path_limit"] += 1
            continue
        counts["existential" if conditional else "fully_shaped"] += 1
        counts["external_templates"] += int(row.producer is None)
        rows.append(
            Candidate(
                row.caller,
                row.target,
                row.span,
                row.statement,
                row.family,
                "structural",
                path,
                row.gaps,
            )
        )
    counts["candidates"] = len(rows)
    return Projection(tuple(rows), counts)


def project(world, focus=None, *, allow_existential=True):
    """For native proposal enumeration. The full source scan is charged."""
    source = Scanner(world)
    records = source.scan()
    verify(world, records)
    return _project(records, source.stats, focus, allow_existential=allow_existential)


def scan(world, focus=None, *, allow_existential=True):
    yield from project(world, focus, allow_existential=allow_existential).rows


def selected(world, choice, *, allow_existential=True):
    """A sketch chooses a replayable source route, never a target string."""
    replayed = check(world, choice)
    return _project(replayed.receipts, {}, allow_existential=allow_existential).rows


def audit(world, projection):
    """Exercise native addressing and structural checks only. Never admit."""
    from pythonstan.tcb_core.gates import witness_routes_v31 as native

    counts = Counter()
    directions = {}
    for row in projection.rows:
        refusal = native.reason(world, row)
        if refusal or not native.signed_target(row):
            counts[refusal or "unsigned_target"] += 1
            continue
        addr, _ = native.identify(world, "delayed", row)
        if addr in directions:
            counts["ambiguous"] += 1
            directions[addr] = None
        else:
            directions[addr] = row
    result = {k: v for k, v in directions.items() if v is not None}
    counts["addressable"] = len(result)
    return result, counts
