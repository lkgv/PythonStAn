"""Optional navigation from an asyncio.run caller to indirectly scheduled bodies.

The input pair relation must already cover both legs. The output describes
possible enclosing frames, never direct invocations or certified reachability.
No target code executes and no prediction flows back to the analysis.
"""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Literal, TypeAlias

Pair: TypeAlias = tuple[str, str]
_Function: TypeAlias = ast.FunctionDef | ast.AsyncFunctionDef
_Kind: TypeAlias = Literal["task", "gather", "done_callback", "generator_shutdown"]


@dataclass(frozen=True, slots=True, order=True)
class LoopEvent:
    caller: str
    coordinator: str
    target: str
    kind: _Kind
    run_line: int
    schedule_line: int

    @property
    def pair(self) -> Pair:
        return self.caller, self.target


@dataclass(frozen=True, slots=True)
class LoopView:
    original: frozenset[Pair]
    events: tuple[LoopEvent, ...]

    @property
    def added(self) -> frozenset[Pair]:
        return frozenset(e.pair for e in self.events) - self.original

    @property
    def pairs(self) -> frozenset[Pair]:
        return self.original | self.added


def _writes(node: ast.AST) -> Iterator[str]:
    # Including nested scopes can only reduce the set of bindings considered.
    for item in ast.walk(node):
        if isinstance(item, ast.Name) and not isinstance(item.ctx, ast.Load):
            yield item.id
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield item.name
        if isinstance(item, ast.alias):
            yield item.asname or item.name.split(".")[0]
        if isinstance(item, ast.arg):
            yield item.arg
        yield from _other_bindings(item)


def _other_bindings(item: ast.AST) -> Iterator[str]:
    if isinstance(item, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and item.name:
        yield item.name
    if isinstance(item, ast.MatchMapping) and item.rest:
        yield item.rest
    if isinstance(item, (ast.Global, ast.Nonlocal)):
        yield from item.names


def _top(node: ast.stmt) -> Iterable[str]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return (node.name,)
    return _writes(node)


def _names(module: str, tree: ast.Module) -> dict[str, str]:
    counts = Counter(name for node in tree.body for name in _top(node))
    if "*" in counts:
        return {}
    names = {"anext": "builtins.anext"} if "anext" not in counts else {}
    for node in tree.body:
        _register(names, module, node)
    return {k: v for k, v in names.items() if counts[k] <= 1}


def _register(names: dict[str, str], module: str, node: ast.stmt) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.decorator_list:
        names[node.name] = module + "." + node.name
    if isinstance(node, ast.Import):
        for link in node.names:
            if link.asname:
                names[link.asname] = link.name
            else:
                root = link.name.partition(".")[0]
                names[root] = root
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        for link in node.names:
            names[link.asname or link.name] = node.module + "." + link.name


@dataclass(frozen=True, slots=True)
class _Body:
    name: str
    node: _Function
    names: Mapping[str, str]
    writes: Counter[str]

    def resolve(self, value: ast.expr) -> str | None:
        if isinstance(value, ast.Name):
            return self.names.get(value.id)
        if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
            parent = self.names.get(value.value.id)
            if parent:
                return parent + "." + value.attr
        return None


def _catalog(sources: Mapping[str, str]) -> dict[str, _Body]:
    if any(name.partition(".")[0] in ("asyncio", "functools", "builtins") for name in sources):
        return {}
    result = {}
    for module, src in sources.items():
        if not all(k.isidentifier() for k in module.split(".")):
            continue
        tree = ast.parse(src)
        names = _names(module, tree)
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names:
                local = Counter(_writes(node))
                free = {k: v for k, v in names.items() if k not in local}
                full = names[node.name]
                result[full] = _Body(full, node, free, local)
    return result


def _kind(body: _Body) -> str:
    if any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(body.node)):
        return "generator" if isinstance(body.node, ast.AsyncFunctionDef) else "iterator"
    return "coroutine" if isinstance(body.node, ast.AsyncFunctionDef) else "ordinary"


def _block(nodes: list[ast.stmt]) -> Iterator[ast.stmt]:
    for node in nodes:
        if isinstance(node, ast.Try):
            yield from _block(node.body)
        if isinstance(node, (ast.Assign, ast.Expr, ast.Return)):
            yield node
        if isinstance(node, (ast.Return, ast.Raise)):
            break


def _runner(body: _Body) -> tuple[int, str] | None:
    if _kind(body) != "ordinary":
        return None
    for st in _block(body.node.body):
        if not isinstance(st, ast.Return) or not isinstance(st.value, ast.Call):
            continue
        call = st.value
        if body.resolve(call.func) != "asyncio.run" or len(call.args) != 1 or call.keywords:
            continue
        task = call.args[0]
        if isinstance(task, ast.Call) and (name := body.resolve(task.func)):
            return call.lineno, name
    return None


def _binding(body: _Body, stmt: ast.stmt) -> str | None:
    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
        return None
    target = stmt.targets[0]
    if isinstance(target, ast.Name) and body.writes[target.id] == 1:
        return target.id
    return None


def _nonempty(seq: ast.expr, values: Mapping[str, ast.expr]) -> bool:
    if isinstance(seq, ast.Name):
        seq = values.get(seq.id, seq)
    return isinstance(seq, (ast.Tuple, ast.List)) and any(
        not isinstance(k, ast.Starred) for k in seq.elts
    )


def _gather(arg: ast.expr, values: Mapping[str, ast.expr]) -> Iterator[ast.Call]:
    if isinstance(arg, ast.Call):
        yield arg
    if not isinstance(arg, ast.Starred):
        return
    seq = arg.value
    if isinstance(seq, (ast.Tuple, ast.List)):
        yield from (v for v in seq.elts if isinstance(v, ast.Call))
    if not isinstance(seq, (ast.GeneratorExp, ast.ListComp)) or len(seq.generators) != 1:
        return
    each = seq.generators[0]
    if each.ifs or each.is_async or not _nonempty(each.iter, values):
        return
    if isinstance(seq.elt, ast.Call):
        yield seq.elt


def _receiver(call: ast.Call, method: str) -> str | None:
    fn = call.func
    if isinstance(fn, ast.Attribute) and fn.attr == method and isinstance(fn.value, ast.Name):
        return fn.value.id
    return None


def _callback(body: _Body, call: ast.Call, values: Mapping[str, ast.expr]) -> str | None:
    name = _receiver(call, "add_done_callback")
    if not name or len(call.args) != 1:
        return None
    source = values.get(name)
    if not isinstance(source, ast.Call) or body.resolve(source.func) != "asyncio.create_task":
        return None
    if any(
        isinstance(c, ast.Call) and _receiver(c, "remove_done_callback") == name
        for c in ast.walk(body.node)
    ):
        return None
    target = call.args[0]
    if (
        isinstance(target, ast.Call)
        and body.resolve(target.func) == "functools.partial"
        and target.args
    ):
        target = target.args[0]
    return body.resolve(target)


def _suspended(body: _Body, call: ast.Call, values: Mapping[str, ast.expr]) -> str | None:
    if len(call.args) != 1 or call.keywords or not isinstance(call.args[0], ast.Name):
        return None
    ident = call.args[0].id
    source = values.get(ident)
    if not isinstance(source, ast.Call):
        return None
    reads = sum(
        isinstance(e, ast.Name) and e.id == ident and isinstance(e.ctx, ast.Load)
        for e in ast.walk(body.node)
    )
    if reads != 1:
        return None
    return body.resolve(source.func)


def _candidates(
    body: _Body, x: ast.AST, values: Mapping[str, ast.expr]
) -> Iterator[tuple[int, str, _Kind]]:
    if isinstance(x, (ast.Lambda, ast.IfExp, ast.BoolOp, ast.GeneratorExp)):
        return
    if isinstance(x, ast.Await) and isinstance(x.value, ast.Call):
        yield from _awaited(body, x.value, values)
    if isinstance(x, ast.Call):
        if body.resolve(x.func) == "asyncio.create_task" and len(x.args) == 1:
            task = x.args[0]
            if isinstance(task, ast.Call) and (dst := body.resolve(task.func)):
                yield x.lineno, dst, "task"
        if dst := _callback(body, x, values):
            yield x.lineno, dst, "done_callback"
    for child in ast.iter_child_nodes(x):
        yield from _candidates(body, child, values)


def _awaited(
    body: _Body, call: ast.Call, values: Mapping[str, ast.expr]
) -> Iterator[tuple[int, str, _Kind]]:
    name = body.resolve(call.func)
    if name == "asyncio.gather":
        for arg in call.args:
            for item in _gather(arg, values):
                if dst := body.resolve(item.func):
                    yield call.lineno, dst, "gather"
    if name == "builtins.anext" and (dst := _suspended(body, call, values)):
        yield call.lineno, dst, "generator_shutdown"


def _events(body: _Body) -> Iterator[tuple[int, str, _Kind]]:
    values: dict[str, ast.expr] = {}
    for st in _block(body.node.body):
        yield from _candidates(body, st, values)
        if isinstance(st, ast.Assign) and (key := _binding(body, st)):
            values[key] = st.value


def _routes(root: _Body, table: Mapping[str, _Body], pairs: frozenset[Pair]) -> Iterator[LoopEvent]:
    entry = _runner(root)
    if entry is None:
        return
    line, name = entry
    coordinator = table.get(name)
    if (root.name, name) not in pairs or not coordinator or _kind(coordinator) != "coroutine":
        return
    required = {
        "task": "coroutine",
        "gather": "coroutine",
        "done_callback": "ordinary",
        "generator_shutdown": "generator",
    }
    for at, target, kind in _events(coordinator):
        dest = table.get(target)
        if target in (name, root.name) or (name, target) not in pairs:
            continue
        if dest and _kind(dest) == required[kind]:
            yield LoopEvent(root.name, name, target, kind, line, at)


def loop_events(sources: Mapping[str, str], pairs: Iterable[Pair]) -> LoopView:
    """Read Python modules by dotted name and normalized input pairs.

    Supports simple top-level functions, direct imports and a single runner
    hop. Decorated or ambiguous bodies, unknown local aliases and missing
    graph links contribute nothing. Ordinary input edges are always retained.
    The event source line belongs to the coordinator, not to the root caller.
    """
    original = frozenset(pairs)
    try:
        table = _catalog(sources)
        events = {x for body in table.values() for x in _routes(body, table, original)}
    except (SyntaxError, ValueError, RecursionError):
        return LoopView(original, ())
    return LoopView(original, tuple(sorted(events)))
