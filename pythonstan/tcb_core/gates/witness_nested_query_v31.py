"""Opt-in terminal dispatch from current, independently checked nested call sites."""

from __future__ import annotations

from collections import Counter
from time import process_time_ns

from pythonstan.tcb_core.gates import (
    witness_family_v31 as family,
    witness_inner_v31 as inner,
)
from pythonstan.tcb_core.options import ContractKind

_MAX_SITES = 4096
_MAX_CLASSES = 32


def _coordinate(q):
    if type(q.scope) is not str or type(q.subject) is not str:
        return
    pieces = q.subject.split(".")
    if len(pieces) != 4 or any(not s.isascii() or not s.isdecimal() or len(s) > 9 for s in pieces):
        return
    return family.norm(q.scope), tuple(map(int, pieces))


def _requests(plan, allowed, count):
    seen = set()
    selected = {}
    for index, q in enumerate(plan.queries):
        if q.kind is not ContractKind.NESTED_EVENT:
            continue
        count["requests"] += 1
        if count["requests"] > _MAX_SITES:
            count["over_request_cap"] += 1
            return {}
        k = _coordinate(q)
        if k is None:
            count["invalid_coordinate"] += 1
            continue
        # A second spelling of the same site cannot rescue a rejected ballot.
        if k in seen:
            count["duplicate_site"] += 1
            selected.pop(k, None)
            continue
        seen.add(k)
        if q.scope != k[0] or q.subject != ".".join(map(str, k[1])) or not inner._class_key(k):
            count["invalid_coordinate"] += 1
            continue
        classes = q.members
        if (
            type(classes) is not tuple
            or len(classes) > _MAX_CLASSES
            or not all(
                family._valid_symbol(c) and c == family.norm(c) and allowed(c) for c in classes
            )
        ):
            count["invalid_class"] += 1
            continue
        if len(set(classes)) != len(classes):
            count["duplicate_class"] += 1
            continue
        if not classes:
            count["abstained"] += 1
            continue
        selected[k] = index, frozenset(classes)
    return selected


def _dispatch(engine, plan, selected, allowed, count):
    # Reconstruct the full class domain and bind its declarations at this revision.
    routes = inner.Routes(engine, allowed)
    offered = {}
    for demand, options in routes.menus():
        key = demand.key
        if key in selected:
            offered[key] = (demand, options) if key not in offered else None
    count.update(routes.count)
    offset = engine.table.count.get("directions", 0) + len(plan.queries)
    for key, (index, names) in selected.items():
        row = offered.get(key)
        if row is None:
            count["unaligned"] += 1
            continue
        demand, options = row
        available = {family.norm(item.cls): item for item in options}
        targets = {item.member.scope.scope_id for item in options}
        if (
            len(available) != len(options)
            or len(targets) != len(options)
            or not names.issubset(available)
        ):
            count["invalid_menu"] += 1
            continue
        count["accepted_sites"] += 1
        count["selected"] += len(names)
        for name in sorted(names):
            inner._emit(engine, demand, available[name], offset + index, count)


def release(engine, plan, *, allow=None):
    """Recheck class names as a unit per coordinate and publish only conditional edges."""
    count = Counter()
    table = engine.table
    if table.stop or not (plan.stage_one and plan.positive_events and plan.conditional_events):
        return count
    started = process_time_ns()

    def allowed(name):
        return family._public(name) and (allow is None or allow(name))

    requests = _requests(plan, allowed, count)
    if not count["requests"]:
        return count
    initial = len(table.events)
    if requests:
        _dispatch(engine, plan, requests, allowed, count)
    count["emitted"] = len(table.events) - initial
    count["cpu_ns"] = process_time_ns() - started
    table.count.update({"nested_" + key: value for key, value in count.items()})
    return count
