"""Control syntax rewrites used by the three-address lowering pass."""

from __future__ import annotations

import ast
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, TypeAlias, TypeGuard

from pythonstan.graph.cfg_model import SourceSpan, extract_ast_span
from pythonstan.utils.ast_helpers import TempVarGenerator

if TYPE_CHECKING:
    from pythonstan.tcb_core.options import AbstractInterpOptions


_Definition: TypeAlias = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_SELF_TYPES = (bool, bytearray, bytes, dict, float, frozenset, int, list, set, str, tuple)
_SELF_MATCHING: Final = frozenset(cls.__name__ for cls in _SELF_TYPES)

_ValueControl: TypeAlias = ast.BoolOp | ast.Compare | ast.IfExp | ast.ListComp
_EagerOperand = ast.Name | ast.Attribute | ast.BinOp | ast.UnaryOp | ast.Tuple | ast.Slice
_Capture: TypeAlias = Callable[[ast.expr], tuple[list[ast.stmt], ast.Name]]
_DEFERRED_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def is_short_circuit_value(node: ast.AST) -> TypeGuard[ast.BoolOp | ast.Compare]:
    """Identify boolean values and chained comparisons that evaluate lazily."""
    return isinstance(node, ast.BoolOp) or (isinstance(node, ast.Compare) and len(node.ops) > 1)


def is_eager_control(node: ast.AST) -> TypeGuard[_ValueControl]:
    """Identify control flow embedded in an otherwise eager operand."""
    if isinstance(node, ast.ListComp):
        return _simple_list_comprehension(node)
    return isinstance(node, ast.IfExp) or is_short_circuit_value(node)


def _simple_list_comprehension(node: ast.ListComp) -> bool:
    if len(node.generators) != 1:
        return False
    generator = node.generators[0]
    if generator.is_async or not isinstance(generator.target, ast.Name):
        return False
    excluded = (*_DEFERRED_COMPREHENSIONS, ast.NamedExpr, ast.Lambda, ast.Await, ast.Call)
    return not any(isinstance(part, excluded) for part in ast.walk(node) if part is not node)


def _list_comprehension(
    node: ast.ListComp, temporaries: TempVarGenerator
) -> tuple[list[ast.stmt], ast.Name]:
    (generator,) = node.generators
    helper, argument, result = (temporaries.next_name() for _ in range(3))
    append = ast.Attribute(_name(result), "append", ast.Load())
    body: list[ast.stmt] = [ast.copy_location(ast.Expr(ast.Call(append, [node.elt], [])), node.elt)]
    for test in reversed(generator.ifs):
        body = [ast.copy_location(ast.If(test, body, []), test)]
    loop = ast.For(generator.target, _name(argument), body, [])
    (definition,) = ast.parse("def _comp(_value): pass").body
    assert isinstance(definition, ast.FunctionDef)
    helper = definition.name = f"{helper}_listcomp"
    definition.args.args[0].arg = argument
    definition.body = [
        _store(result, ast.List([], ast.Load()), node),
        loop,
        ast.Return(_name(result)),
    ]
    load, store = temporaries.next_load_store_pair(node)
    invoke = ast.Assign([store], ast.Call(_name(helper), [generator.iter], []))
    return [ast.copy_location(definition, node), ast.copy_location(invoke, node)], load


def lower_value_control(
    node: _ValueControl,
    temporaries: TempVarGenerator,
    file_path: str,
    options: AbstractInterpOptions | None,
) -> tuple[list[ast.stmt], ast.Name]:
    """Produce the branch statements and their common exact value variable."""
    if isinstance(node, ast.ListComp):
        return _list_comprehension(node, temporaries)
    load, store = temporaries.next_load_store_pair(node)
    if isinstance(node, ast.BoolOp):
        span = extract_ast_span(node, file_path)
        code = desugar_short_circuit_boolop(
            node, temporaries.next_name, span, options=options, result=load.id
        )
    elif isinstance(node, ast.IfExp):
        yes = ast.copy_location(ast.Assign([store], node.body), node.body)
        no = ast.copy_location(ast.Assign([store], node.orelse), node.orelse)
        code = [ast.copy_location(ast.If(node.test, [yes], [no]), node)]
    else:
        code = desugar_chained_compare(node, load.id, temporaries.next_name)
    return code, load


def _ordered_operand(node: ast.expr) -> bool:
    atomic = ast.Name, ast.Constant
    match node:
        case ast.Call(func=ast.Name(), args=args, keywords=[]):
            return all(isinstance(arg, atomic) for arg in args)
        case ast.Subscript(slice=ast.UnaryOp(op=op, operand=ast.Constant(value=int()))):
            return isinstance(op, (ast.UAdd, ast.USub))
        case ast.Subscript(slice=index):
            return isinstance(index, (*atomic, ast.Slice, ast.Tuple))
        case ast.Constant(value=value):
            return isinstance(value, (str, bytes, int, float, type(None)))
        case ast.ListComp():
            return _simple_list_comprehension(node)
        case _:
            return isinstance(node, _EagerOperand | _ValueControl)


def _can_lower_augmented(node: ast.AugAssign) -> bool:
    match node.value:
        case ast.IfExp(
            test=ast.Name(),
            body=ast.Call(
                func=ast.Attribute(value=ast.Name()),
                args=[ast.Starred(value=ast.Name())],
                keywords=[],
            ),
            orelse=ast.Constant(),
        ) if isinstance(node.target, ast.Name):
            return True
    if not any(is_eager_control(part) for part in ast.walk(node.value)):
        return False
    return all(
        _ordered_operand(part)
        for part in ast.walk(node)
        if isinstance(part, ast.expr) and part is not node.target
    )


def lower_augmented_control(
    node: ast.AugAssign, temporaries: TempVarGenerator, capture: _Capture
) -> list[ast.stmt] | None:
    """Capture location and old value before lowering control in the RHS."""
    if not _can_lower_augmented(node):
        return None
    target = copy(node.target)
    before: list[ast.stmt] = []
    if isinstance(target, (ast.Attribute, ast.Subscript)):
        before, target.value = capture(target.value)
    if isinstance(target, ast.Subscript):
        index_code, target.slice = capture(target.slice)
        before.extend(index_code)
    loaded = copy(target)
    assert isinstance(loaded, (ast.Name, ast.Attribute, ast.Subscript))
    loaded.ctx = ast.Load()
    old, store = temporaries.next_load_store_pair(node.target)
    before.append(ast.copy_location(ast.Assign([store], loaded), node.target))
    rhs, right = capture(node.value)
    if any(is_eager_control(part) for stmt in (*before, *rhs) for part in ast.walk(stmt)):
        return None
    apply = ast.copy_location(ast.AugAssign(store, node.op, right), node)
    write = ast.copy_location(ast.Assign([target], old), node.target)
    return [*before, *rhs, apply, write]


def _name(name: str) -> ast.Name:
    return ast.Name(id=name, ctx=ast.Load())


def _store(name: str, value: ast.expr, at: ast.AST) -> ast.Assign:
    assignment = ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=value)
    return ast.copy_location(assignment, at)


def _call(function: ast.expr, *args: ast.expr) -> ast.Call:
    return ast.Call(func=function, args=list(args), keywords=[])


def _attr(value: ast.expr, attr: str) -> ast.Attribute:
    return ast.Attribute(value=value, attr=attr, ctx=ast.Load())


def _index(value: ast.expr, key: ast.expr) -> ast.Subscript:
    return ast.Subscript(value=value, slice=key, ctx=ast.Load())


def _and(tests: list[ast.expr]) -> ast.expr:
    return ast.BoolOp(op=ast.And(), values=tests) if len(tests) > 1 else tests[0]


def _compare(left: ast.expr, operator: ast.cmpop, right: ast.expr) -> ast.Compare:
    return ast.Compare(left=left, ops=[operator], comparators=[right])


def desugar_decorator_chain(def_node: _Definition, tmp_gen: TempVarGenerator) -> list[ast.stmt]:
    """Apply decorators from the innermost outward after the raw definition."""
    raw = copy(def_node)
    raw.decorator_list = []
    result: list[ast.stmt] = [raw]
    value = def_node.name
    decorator_count = len(def_node.decorator_list)
    for index, decorator in enumerate(reversed(def_node.decorator_list)):
        target = def_node.name if index + 1 == decorator_count else tmp_gen.next_name()
        result.append(_store(target, _call(decorator, _name(value)), decorator))
        value = target
    return result


@dataclass(frozen=True, slots=True)
class _Pattern:
    test: ast.expr
    bindings: tuple[tuple[str, ast.expr], ...] = ()


def _combine(tests: list[ast.expr], parts: list[_Pattern]) -> _Pattern:
    tests.extend(part.test for part in parts)
    return _Pattern(_and(tests), tuple(binding for part in parts for binding in part.bindings))


def _sequence_pattern(
    value: ast.expr, pattern: ast.MatchSequence, gen: TempVarGenerator
) -> _Pattern:
    items = pattern.patterns
    star = next((i for i, item in enumerate(items) if isinstance(item, ast.MatchStar)), -1)
    size = len(items)
    comparison: ast.cmpop = ast.Eq() if star < 0 else ast.GtE()
    excluded: list[ast.expr] = [_name(n) for n in ("str", "bytes", "bytearray", "dict")]
    str_types = ast.Tuple(elts=excluded, ctx=ast.Load())
    required = ast.Constant(size if star < 0 else size - 1)
    tests: list[ast.expr] = [
        ast.UnaryOp(op=ast.Not(), operand=_call(_name("isinstance"), value, str_types)),
        _call(_name("hasattr"), value, ast.Constant("__getitem__")),
        _call(_name("hasattr"), value, ast.Constant("__len__")),
        _compare(_call(_name("len"), value), comparison, required),
    ]
    parts: list[_Pattern] = []
    for i, item in enumerate(items):
        projection: ast.expr
        if isinstance(item, ast.MatchStar):
            end = ast.Constant(i + 1 - size) if i + 1 < size else None
            projection = _call(_name("list"), _index(value, ast.Slice(ast.Constant(i), end, None)))
        else:
            offset = i - size if 0 <= star < i else i
            projection = _index(value, ast.Constant(offset))
        parts.append(_pattern(projection, item, gen))
    return _combine(tests, parts)


def _mapping_pattern(value: ast.expr, pattern: ast.MatchMapping, gen: TempVarGenerator) -> _Pattern:
    keys = pattern.keys
    tests: list[ast.expr] = [_call(_name("hasattr"), value, ast.Constant("get"))]
    tests.extend(_compare(key, ast.In(), value) for key in keys)
    parts = [
        _pattern(_index(value, key), p, gen) for key, p in zip(keys, pattern.patterns, strict=True)
    ]
    result = _combine(tests, parts)
    if pattern.rest is None:
        return result
    rest_key, rest_value = gen.next_name(), gen.next_name()
    names: list[ast.expr] = [ast.Name(id=n, ctx=ast.Store()) for n in (rest_key, rest_value)]
    predicate = _compare(_name(rest_key), ast.NotIn(), ast.Tuple(elts=keys, ctx=ast.Load()))
    source = _call(_attr(value, "items"))
    iteration = ast.comprehension(ast.Tuple(elts=names, ctx=ast.Store()), source, [predicate], 0)
    rest = ast.DictComp(_name(rest_key), _name(rest_value), [iteration])
    return _Pattern(result.test, (*result.bindings, (pattern.rest, rest)))


def _class_pattern(value: ast.expr, pattern: ast.MatchClass, gen: TempVarGenerator) -> _Pattern:
    checks: list[ast.expr] = [_call(_name("isinstance"), value, pattern.cls)]
    attrs: list[ast.expr] = []
    builtin_self = isinstance(pattern.cls, ast.Name) and pattern.cls.id in _SELF_MATCHING
    if builtin_self and len(pattern.patterns) == 1:
        attrs.append(value)
    elif pattern.patterns:
        empty = ast.Tuple(elts=[], ctx=ast.Load())
        names = _call(_name("getattr"), pattern.cls, ast.Constant("__match_args__"), empty)
        required = ast.Constant(len(pattern.patterns))
        checks.append(_compare(_call(_name("len"), names), ast.GtE(), required))
        for i in range(len(pattern.patterns)):
            name = _index(names, ast.Constant(i))
            checks.append(_call(_name("hasattr"), value, name))
            attrs.append(_call(_name("getattr"), value, name))
    for name_text in pattern.kwd_attrs:
        checks.append(_call(_name("hasattr"), value, ast.Constant(name_text)))
        attrs.append(_attr(value, name_text))
    subpatterns = [*pattern.patterns, *pattern.kwd_patterns]
    return _combine(checks, [_pattern(a, p, gen) for a, p in zip(attrs, subpatterns, strict=True)])


def _or_pattern(value: ast.expr, pattern: ast.MatchOr, gen: TempVarGenerator) -> _Pattern:
    alternatives = [_pattern(value, part, gen) for part in pattern.patterns]
    destinations = {name: gen.next_name() for name, _ in alternatives[0].bindings}
    tests: list[ast.expr] = []
    for alt in alternatives:
        capture: list[ast.expr] = [
            ast.NamedExpr(target=ast.Name(id=destinations[name], ctx=ast.Store()), value=expr)
            for name, expr in alt.bindings
        ]
        tests.append(
            _and([alt.test, ast.Tuple(elts=capture, ctx=ast.Load())]) if capture else alt.test
        )
    bindings = tuple((name, _name(temp)) for name, temp in destinations.items())
    return _Pattern(ast.BoolOp(op=ast.Or(), values=tests), bindings)


def _capture(pattern: _Pattern, name: str | None, value: ast.expr) -> _Pattern:
    if name is not None:
        return _Pattern(pattern.test, (*pattern.bindings, (name, value)))
    return pattern


def _pattern(value: ast.expr, part: ast.pattern, gen: TempVarGenerator) -> _Pattern:
    match part:
        case ast.MatchValue(value=expected):
            return _Pattern(_compare(value, ast.Eq(), expected))
        case ast.MatchSingleton(value=expected):
            return _Pattern(_compare(value, ast.Is(), ast.Constant(expected)))
        case ast.MatchAs(pattern=nested, name=name):
            result = _pattern(value, nested, gen) if nested else _Pattern(ast.Constant(True))
            return _capture(result, name, value)
        case ast.MatchStar(name=name):
            return _capture(_Pattern(ast.Constant(True)), name, value)
        case ast.MatchSequence():
            return _sequence_pattern(value, part, gen)
        case ast.MatchMapping():
            return _mapping_pattern(value, part, gen)
        case ast.MatchClass():
            return _class_pattern(value, part, gen)
        case ast.MatchOr():
            return _or_pattern(value, part, gen)
    return _Pattern(ast.Constant(True))


def desugar_match_statement(node: ast.Match, tmp_gen: TempVarGenerator) -> list[ast.stmt]:
    """Bind the subject once and stage each pattern, guard, and chosen body in order."""
    subject = tmp_gen.next_name()
    finished = tmp_gen.next_name()
    result: list[ast.stmt] = [
        _store(subject, node.subject, node),
        _store(finished, ast.Constant(False), node),
    ]
    for case in node.cases:
        pattern = _pattern(_name(subject), case.pattern, tmp_gen)
        bindings: list[ast.stmt] = [
            _store(name, value, case.pattern) for name, value in pattern.bindings
        ]
        body = [_store(finished, ast.Constant(True), case.pattern), *case.body]
        if case.guard is not None:
            body = [ast.copy_location(ast.If(test=case.guard, body=body, orelse=[]), case.pattern)]
        test = _and([ast.UnaryOp(op=ast.Not(), operand=_name(finished)), pattern.test])
        result.append(
            ast.copy_location(ast.If(test=test, body=[*bindings, *body], orelse=[]), case.pattern)
        )
    return result


def lower_trystar_to_try(node: ast.TryStar) -> ast.Try:
    """Keep group-handler code and bindings in the conservative ordinary try form."""
    plain = ast.Try(list(node.body), list(node.handlers), list(node.orelse), list(node.finalbody))
    return ast.copy_location(plain, node)


def _continue_if(test: ast.expr, body: list[ast.stmt], truth: bool, at: ast.AST) -> ast.If:
    arms: tuple[list[ast.stmt], list[ast.stmt]] = (body, []) if truth else ([ast.Pass()], body)
    return ast.copy_location(ast.If(test, *arms), at)


def _truth_test(value: ast.expr, options: AbstractInterpOptions | None, builtin: bool) -> ast.expr:
    if builtin and (options is None or options.enable_short_circuit_cofactoring):
        return value
    return ast.UnaryOp(ast.Not(), ast.UnaryOp(ast.Not(), value))


def _staged(
    steps: list[list[ast.stmt]], test: ast.expr, when: bool, alloc: Callable[[], str], at: ast.AST
) -> list[ast.stmt]:
    first, *remaining = steps
    if len(remaining) == 1:
        return [*first, _continue_if(test, remaining[0], when, at)]
    active = alloc()
    yes, no = _store(active, ast.Constant(when), at), _store(active, ast.Constant(not when), at)
    decide = ast.copy_location(ast.If(test=test, body=[yes], orelse=[no]), at)
    result = [*first, decide]
    for step in remaining[:-1]:
        result.append(_continue_if(_name(active), [*step, decide], True, at))
    return [*result, _continue_if(_name(active), remaining[-1], True, at)]


def desugar_short_circuit_boolop(
    op: ast.BoolOp,
    alloc_tmp: Callable[[], str],
    span: SourceSpan,
    *,
    options: AbstractInterpOptions | None = None,
    result: str | None = None,
) -> list[ast.stmt]:
    """Keep the selected operand and test each reached nonfinal operand once."""
    origin = copy(op)
    if not hasattr(origin, "lineno"):
        origin.lineno, origin.col_offset = max(1, span.start_line), span.start_col
    target = alloc_tmp() if result is None else result
    steps: list[list[ast.stmt]] = [[_store(target, value, origin)] for value in op.values]
    builtin = all(isinstance(value, ast.Constant) for value in op.values[:-1])
    test = _truth_test(_name(target), options, builtin)
    return _staged(steps, test, isinstance(op.op, ast.And), alloc_tmp, origin)


def desugar_chained_compare(
    node: ast.Compare,
    result: str,
    alloc_tmp: Callable[[], str],
    *,
    predicate: bool = False,
    invert: bool = False,
) -> list[ast.stmt]:
    """Bind each comparison operand once, only on paths that reach it."""
    names = [alloc_tmp() for _ in range(len(node.comparators) + 1)]
    steps: list[list[ast.stmt]] = []
    for index, operand in enumerate(node.comparators):
        left, right = names[index], names[index + 1]
        pair = _compare(_name(left), node.ops[index], _name(right))
        operation: list[ast.stmt] = [_store(result, pair, node)]
        if predicate:
            operation = desugar_truth_test(pair, result, alloc_tmp, invert=invert)
        steps.append([_store(right, operand, node), *operation])
    test = _truth_test(_name(result), None, False)
    return [_store(names[0], node.left, node), *_staged(steps, test, not invert, alloc_tmp, node)]


def desugar_truth_test(
    node: ast.expr, result: str, alloc_tmp: Callable[[], str], *, invert: bool = False
) -> list[ast.stmt]:
    """Compute conditional truth without retesting a short-circuited operand."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return desugar_truth_test(node.operand, result, alloc_tmp, invert=not invert)
    if isinstance(node, ast.BoolOp):
        steps = [desugar_truth_test(op, result, alloc_tmp, invert=invert) for op in node.values]
        when = isinstance(node.op, ast.And) != invert
        return _staged(steps, _name(result), when, alloc_tmp, node)
    if isinstance(node, ast.Compare) and len(node.ops) > 1:
        return desugar_chained_compare(node, result, alloc_tmp, predicate=True, invert=invert)
    yes: list[ast.stmt] = [_store(result, ast.Constant(not invert), node)]
    no: list[ast.stmt] = [_store(result, ast.Constant(invert), node)]
    test = _truth_test(node, None, isinstance(node, ast.Constant))
    return [ast.copy_location(ast.If(test=test, body=yes, orelse=no), node)]


def desugar_with_statement(node: ast.With | ast.AsyncWith) -> list[ast.stmt]:
    """Nest context items without replacing Python's sync or async protocol."""
    body = node.body
    for item in reversed(node.items):
        body = [ast.copy_location(type(node)([item], body, node.type_comment), node)]
    return body
