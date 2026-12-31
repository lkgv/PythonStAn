"""Read-only body entry approximation for a CPython profiler's nearest project frame.

The native relation, source-level schedules and possible body entries are distinct.
This client assumes standard event-loop scheduling, no frame introspection, no
replacement of imported modules or hooks, and ordinary generated dataclass methods.
It cannot affect the solver, the proof state or a negative conclusion.
"""
from __future__ import annotations

import ast
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from pythonstan.clients_and_eval import asyncio_events_v31 as loops

Pair = loops.Pair
Location = tuple[str, str, int]


@dataclass(frozen=True, slots=True, order=True)
class Detail:
    site: Location
    kind: str
    origin: str = ""


@dataclass(frozen=True, slots=True)
class Observations:
    direct: frozenset[Pair]
    scheduled: tuple[loops.LoopEvent, ...]
    secondary: tuple[Detail, ...]

    @property
    def pairs(self) -> frozenset[Pair]:
        residual = self.direct - {e.site[:2] for e in self.secondary}
        return residual | frozenset(e.pair for e in self.scheduled)


def _ambiguous(body):
    return any(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda))
               for st in body.node.body for x in ast.walk(st))


def _ordinary(sources, pairs):
    labels = {b.split(".")[-1] for _, b in pairs} | {
        "create_task", "set_task_factory", "eager_task_factory", "run",
        "gather", "partial", "add_done_callback", "dataclass",
    }
    if any(k.split(".")[0] == "dataclasses" for k in sources):
        return False
    for text in sources.values():
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Attribute) and (
                not isinstance(node.ctx, ast.Load) or node.attr in {"set_task_factory", "eager_task_factory"}
            ):
                if node.attr in labels:
                    return False
            if isinstance(node, ast.Name) and node.id in {"exec", "eval", "setattr", "globals", "locals"}:
                return False
    return True


def _once(body, name, line):
    refs = [n.lineno for st in body.node.body for n in ast.walk(st)
            if isinstance(n, (ast.Name, ast.Attribute)) and body.resolve(n) == name]
    return refs == [line]


def _single_gen(body):
    candidates = [n for st in body.node.body for n in ast.walk(st) if isinstance(n, ast.GeneratorExp)]
    if len(candidates) == 1 and isinstance(candidates[0].elt, ast.Call):
        return candidates[0]
    return None


def _generators(table, original, positions):
    """A scheduler can receive a sequence of coroutine objects from a generator frame."""
    for outer in table.values():
        scope = outer.name + ".<locals>.<genexpr>"
        if (outer.name, scope) not in original or _ambiguous(outer):
            continue
        gen = _single_gen(outer)
        if gen is None:
            continue
        name = outer.resolve(gen.elt.func)
        if not name or (scope, name) not in original:
            continue
        if positions[outer.name, scope] != {gen.lineno} or positions[scope, name] != {gen.elt.lineno}:
            continue
        if _once(outer, name, gen.lineno) and _gathered(outer, gen):
            yield (outer.name, name), scope


def _gathered(body, expr):
    for node in ast.walk(body.node):
        if not isinstance(node, ast.Await) or not isinstance(node.value, ast.Call):
            continue
        gather = node.value
        if body.resolve(gather.func) != "asyncio.gather" or gather.keywords:
            continue
        for arg in gather.args:
            if isinstance(arg, ast.Starred) and arg.value is expr:
                return True
    return False


def _confirmed_origin(body, event, locations):
    if event.kind == "generator_shutdown":
        return len(locations) == 1 and _once(body, event.target, next(iter(locations)))
    return locations == {event.schedule_line} and _once(body, event.target, event.schedule_line)


def _route(x, via, table, positions):
    origin = via.get((x.coordinator, x.target), x.coordinator)
    caller, target = table[x.coordinator], table[x.target]
    if _ambiguous(caller) or _ambiguous(target) or _ambiguous(table[x.caller]):
        return None
    if positions[x.caller, x.coordinator] != {x.run_line}:
        return None
    if not _once(table[x.caller], x.coordinator, x.run_line):
        return None
    if x.kind == "gather" and origin == x.coordinator and _single_gen(caller):
        return None
    return origin if _confirmed_origin(caller, x, positions[origin, x.target]) else None


def _schedules(table, original, positions):
    via = dict(_generators(table, original, positions))
    extended = original | frozenset(via)
    for root in table.values():
        for event in loops._routes(root, table, extended):
            who = _route(event, via, table, positions)
            if who:
                yield event, who


def _unused(body, st):
    if isinstance(st, ast.Expr):
        return True
    if not isinstance(st, ast.Assign) or len(st.targets) != 1:
        return False
    local = st.targets[0]
    if not isinstance(local, ast.Name) or body.writes[local.id] != 1:
        return False
    return not any(isinstance(k, ast.Name) and isinstance(k.ctx, ast.Load) and k.id == local.id
                   for k in ast.walk(body.node))


def _discarded(table, original, positions):
    for body in table.values():
        if _ambiguous(body):
            continue
        for st in body.node.body:
            if not _unused(body, st) or not isinstance(st.value, ast.Call):
                continue
            line = st.value.lineno
            name = body.resolve(st.value.func)
            target = table.get(name)
            if not target or _ambiguous(target) or loops._kind(target) != "iterator":
                continue
            pair = body.name, target.name
            if pair in original and positions[pair] == {line} and _once(body, name, line):
                yield Detail((*pair, line), "generator_object")


def _dataclass(cls, names):
    if cls.bases or cls.keywords or len(cls.decorator_list) != 1:
        return False
    decorator, = cls.decorator_list
    if not isinstance(decorator, ast.Name) or names.get(decorator.id) != "dataclasses.dataclass":
        return False
    if any(not isinstance(m, ast.FunctionDef) or m.decorator_list for m in cls.body):
        return False
    labels = Counter(m.name for m in cls.body)
    return labels["__post_init__"] == 1 and not any(
        k in labels for k in ("__new__", "__init__", "__getattribute__")
    )


def _generated(module, source):
    tree = ast.parse(source)
    names = loops._names(module, tree)
    counts = Counter(k for st in tree.body for k in loops._top(st))
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or counts[cls.name] != 1:
            continue
        if _dataclass(cls, names):
            yield module + "." + cls.name


def _companion(body, owner, lines):
    return not _ambiguous(body) and any(
        isinstance(k, ast.Call) and k.lineno in lines and body.resolve(k.func) == owner
        for st in body.node.body for k in ast.walk(st)
    )


def _synthetic(sources, table, original, positions):
    for module, src in sources.items():
        for owner in _generated(module, src):
            post = owner + ".__post_init__"
            if (owner, post) not in original or positions[owner, post] != {0}:
                continue
            for caller, callee in original:
                if caller in table and callee == post and _companion(table[caller], owner, positions[caller, post]):
                    yield Detail((owner, post, 0), "generated_initializer")
                    break


def body_entries(sources: Mapping[str, str], pairs: Iterable[Pair],
                 locations: Iterable[Location]) -> Observations:
    """Classify edges with source and line evidence, never using execution labels."""
    original = frozenset(pairs)
    positions = defaultdict(set)
    for a, b, n in locations:
        positions[a, b].add(n)
    try:
        if not _ordinary(sources, original):
            return Observations(original, (), ())
        table = loops._catalog(sources)
        records = set(_schedules(table, original, positions))
        excluded = set(_discarded(table, original, positions))
        excluded.update(_synthetic(sources, table, original, positions))
    except (SyntaxError, ValueError, RecursionError):
        return Observations(original, (), ())
    for event, origin in records:
        if event.kind != "generator_shutdown":
            excluded.add(Detail((origin, event.target, event.schedule_line), event.kind, event.caller))
    return Observations(original, tuple(sorted({e for e, _ in records})), tuple(sorted(excluded)))
