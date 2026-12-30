#!/usr/bin/env python3
"""Audit production ASTs without executing them."""

from __future__ import annotations

import argparse
import ast
import json
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, cast

if not TYPE_CHECKING and __package__:
    from scripts import verify_task as task_validation
else:
    import verify_task as task_validation

MANIFEST = task_validation.MANIFEST_NAME
Names = task_validation.Names
_name = task_validation.ast_name
_nodes = task_validation.body_nodes
_tail = task_validation.name_tail
_functions = task_validation.scoped_functions
_Fn = ast.FunctionDef | ast.AsyncFunctionDef
_DISPATCH = ("constraint_builder", "incremental_solver", "oop_mro_processor", "call_bind_processor",
             "container_iter_processor", "multi_hop_encoder", "transfer_engine", "branch_refiner",
             "ir_cfg_builder", "cfg_stmt_lowerer")
_PURE = ("select_", "compute_", "encode_", "check_", "verify_", "join", "meet", "widen",
         "narrow", "refine", "step_", "materialize_metaclass_", "linearize_", "merge_", "evaluate_", "resolve_")
_IMMUTABLE = ("ImmutableMap", "ImmutableSet", "AdaptiveBitSet", "ProductLatticeVal",
              "IntLattice", "StrLattice", "TupleDisjVal", "DictMapVal")
_UPDATES = ("put", "remove", "union", "add", "join", "meet", "widen", "narrow")
_CONFIG_NAMES = ("cfg", "config", "opts", "options", "pointer", "ai")
_CONFIG_CLASSES = ("AnalysisConfig", "PointerAnalysisOptions", "AbstractInterpOptions")
_SENTINELS = ("UNAVAILABLE", "TODO", "FIXME", "HACK_STUB", "NOT_IMPLEMENTED")
_PRODUCT = "pythonstan/tcb_core/lattice/product_lattice.py"
_QUOTIENT = "max_const_quotient_k"
_LEGACY_SHA256 = "ecfa4645927a117f13bfaaeb2676b91401862245ab39ff4479f8c5924f4fb992"
_ORGANS = ("pythonstan.frontend.", "pythonstan.tcb_core.", "pythonstan.untrusted_llm.")
_ITERATOR_CALLBACKS = frozenset(("builtins.map", "builtins.filter"))
_KEY_CALLBACKS = frozenset(("builtins.sorted", "builtins.min", "builtins.max"))
_ORCHESTRATOR_API = "pythonstan.tcb_core.orchestrator.DemandDrivenOrchestrator.run_project"

@dataclass(frozen=True, slots=True)
class WiringViolation:
    rule_id: str
    rel_path: str
    line: int
    symbol: str
    message: str

@dataclass(frozen=True, slots=True)
class ModuleSymbolIndex:
    rel_path: str
    module_qualname: str
    tree: ast.Module
    import_aliases: Names
    non_none_functions: frozenset[str]

Findings = list[WiringViolation]
def _index(root: Path, path: Path) -> ModuleSymbolIndex:
    return ModuleSymbolIndex(*task_validation.module_source_index(root, path))

def index_production_package(repo_root: Path) -> tuple[ModuleSymbolIndex, ...]:
    return tuple(_index(repo_root, p) for p in sorted((repo_root / "pythonstan").rglob("*.py")))
def _contexts(m: ModuleSymbolIndex) -> Iterator[tuple[str, Sequence[ast.stmt], Names]]:
    return task_validation.source_contexts(m.module_qualname, m.tree, m.import_aliases, None)
def _issue(path: str, code: int, node: ast.AST, msg: str, sym: str = "") -> WiringViolation:
    return WiringViolation(f"WIRING{code:03}", path, getattr(node, "lineno", 1), sym, msg)

def _dispatch(node: ast.AST, env: Names) -> tuple[ast.AST, str] | None:
    match node:
        case ast.match_case(guard=None, pattern=ast.MatchAs(name=None, pattern=None), body=body):
            match body:
                case [ast.Expr(value=ast.Call(func=fn))] if _name(fn, env) == "typing.assert_never":
                    return None
            return body[0], "Non-exhaustive dispatch"
        case ast.FunctionDef() | ast.AsyncFunctionDef() if node.name.lstrip("_").startswith(
            ("transfer", "translate", "dispatch", "encode")):
            end = node.body[-1]
            if isinstance(end, ast.Return) and _open_return(end.value, env):
                return end, "Unconditional open fallback"
    return None
def _open_return(value: ast.expr | None, env: Names) -> bool:
    return value is not None and not isinstance(value, ast.IfExp | ast.Lambda) and any(
        _tail(_name(n, env)) == "EXT_OPEN_TOP" or isinstance(n, ast.Call) and _name(n.func, env) == "self.opened"
        for n in ast.walk(value))
def _bound_arguments(call: ast.Call, fn: _Fn, skip: int) -> dict[str, ast.expr]:
    positional = (arg.arg for arg in (*fn.args.posonlyargs, *fn.args.args)[skip:])
    return dict(zip(positional, call.args, strict=False)) | {kw.arg: kw.value for kw in call.keywords if kw.arg}

Values = set[str]
Scope = dict[str, Values]

@dataclass
class _CallEvidence:
    functions: dict[str, _Fn] = field(default_factory=dict)
    bases: dict[str, Values] = field(default_factory=dict)
    constructors: dict[str, tuple[str, ...]] = field(default_factory=dict)
    properties: Values = field(default_factory=set)
    slots: Scope = field(default_factory=lambda: defaultdict(set))
    scopes: dict[str, Scope] = field(default_factory=dict)
    tuples: dict[ast.Tuple, str] = field(default_factory=dict)
    lengths: dict[str, int] = field(default_factory=dict)
    calls: Values = field(default_factory=set)
    def index(self, module: ModuleSymbolIndex) -> None:
        aliases = module.import_aliases
        scope = self.scopes[module.module_qualname] = {k: {v} for k, v in aliases.items()}
        for name, fn, _ in _functions(module.tree.body, module.module_qualname):
            self.functions[name] = fn
            if {_name(d, aliases) for d in fn.decorator_list} & {"property", "builtins.property"}:
                self.properties.add(name)
        for cls in (n for n in module.tree.body if isinstance(n, ast.ClassDef)):
            self.index_class(aliases[cls.name], cls, aliases, scope)
    def index_class(self, owner: str, cls: ast.ClassDef, aliases: Names, scope: Scope) -> None:
        self.scopes[owner] = scope
        self.bases[owner] = {_name(base, aliases) for base in cls.bases}
        fields = _annotations(cls)
        self.slots.update({f"{owner}.{key}": {_name(n.annotation, aliases)} for key, n in fields
                           if isinstance(n.annotation, ast.Name | ast.Attribute)})
        if "dataclass" in _tags(cls, aliases):
            self.constructors[owner] = tuple(key for key, _ in fields)
    def read(self, owners: Values, attr: str) -> Values:
        result: Values = set()
        for owner in owners:
            key = f"{owner}.{attr}"
            result.update(self.slots.get(key, ()))
            if key in self.properties:
                self.calls.add(key)
            elif key in self.functions or key in self.scopes or attr == "read_string":
                result.add(key)
        return result

    def values(self, node: ast.AST | None, env: Scope) -> Values:
        match node:
            case ast.Name(id=name):
                return env.get(name, {f"builtins.{name}"} & (_ITERATOR_CALLBACKS | _KEY_CALLBACKS))
            case ast.Attribute(value=base, attr=name):
                return self.read(self.values(base, env), name)
            case ast.Call(func=fn):
                return self.invoke(node, self.values(fn, env), env)
            case ast.IfExp(test=test, body=yes, orelse=no):
                return self.values(yes, self.narrow(test, env)) | self.values(no, env)
            case ast.Tuple(elts=items):
                key = self.tuples.setdefault(node, f"@tuple:{len(self.tuples)}")
                self.lengths[key] = len(items)
                for index, item in enumerate(items):
                    self.slots[f"{key}.{index}"].update(self.values(item, env))
                return {key}
            case ast.BoolOp(op=ast.Or(), values=items):
                return set().union(*(self.values(item, env) for item in items))
        return set()

    def narrow(self, test: ast.expr, env: Scope) -> Scope:
        match test:
            case ast.Call(func=ast.Name("isinstance"), args=[ast.Name(id=name), contract]):
                contracts = self.values(contract, env)
                return env | {name: {kind for kind in env.get(name, ())
                                     if any(self.supports(kind, c) for c in contracts)}}
        return env
    def supports(self, owner: str, contract: str) -> bool:
        if owner == contract or contract in self.bases.get(owner, ()):
            return True
        members = (m for m in self.functions if m.rpartition(".")[0] == contract)
        return bool(self.bases.get(contract, set()) & {"typing.Protocol", "typing_extensions.Protocol"}) and all(
            f"{owner}.{_tail(m)}" in self.functions for m in members)
    def unpack(self, values: Values, length: int) -> list[Values]:
        return [set().union(*(self.slots.get(f"{key}.{index}", ()) for key in values
                             if self.lengths.get(key) == length)) for index in range(length)]

    def args(self, node: ast.Call, env: Scope) -> Iterator[Values]:
        for arg in node.args:
            if not isinstance(arg, ast.Starred):
                yield self.values(arg, env)
                continue
            values = self.values(arg.value, env)
            lengths = {self.lengths.get(key) for key in values}
            if len(lengths) != 1 or (length := lengths.pop()) is None:
                return
            yield from self.unpack(values, length)
    def invoke(self, node: ast.Call, callees: Values, env: Scope) -> Values:
        args = list(self.args(node, env))
        kwargs = {kw.arg: self.values(kw.value, env) for kw in node.keywords if kw.arg}
        self.calls.update(self.standard_callbacks(callees, args, kwargs))
        partial = "functools.partial" in callees and bool(args)
        if partial:
            callees, *args = args
        result: Values = set()
        for callee in callees:
            if callee in self.bases:
                result.add(callee)
                names = self.constructors.get(callee, ())
                for name, values in (dict(zip(names, args, strict=False)) | kwargs).items():
                    self.slots[f"{callee}.{name}"].update(values)
                callee += ".__init__"
            if callee in self.functions:
                self.bind(callee, self.functions[callee], args, kwargs)
                result.update(self.slots.get(f"{callee}:return", ()))
        return callees if partial else result
    def standard_callbacks(self, callees: Values, args: list[Values], kwargs: Scope) -> Values:
        if args and callees & _ITERATOR_CALLBACKS:
            return args[0]
        return kwargs.get("key", set()) if callees & _KEY_CALLBACKS else set()
    def bind(self, callee: str, fn: _Fn, args: list[Values], kwargs: Scope) -> None:
        owner = callee.rpartition(".")[0]
        params = (*fn.args.posonlyargs, *fn.args.args)
        defaults = zip(reversed(params), reversed(fn.args.defaults), strict=False)
        bound = dict(zip((p.arg for p in params[int(owner in self.bases):]), args, strict=False)) | kwargs
        for param, default in (*defaults, *zip(fn.args.kwonlyargs, fn.args.kw_defaults, strict=True)):
            if param.arg not in bound:
                bound[param.arg] = self.values(default, self.scopes.get(owner, {}))
        for param, values in bound.items():
            self.slots[f"{callee}:{param}"].update(values)
    def store(self, target: ast.expr, values: Values, env: Scope) -> None:
        match target:
            case ast.Name(id=name):
                env[name] = values
            case ast.Attribute(value=base, attr=name):
                for owner in self.values(base, env):
                    self.slots[f"{owner}.{name}"].update(values)
            case ast.Tuple(elts=items) | ast.List(elts=items):
                for item, position in zip(items, self.unpack(values, len(items)), strict=True):
                    self.store(item, position, env)
    def scan(self, scope: str, nodes: Sequence[ast.AST], env: Scope, names: Names) -> None:
        for node in nodes:
            match node:
                case (ast.Assign(targets=[target], value=value) | ast.AnnAssign(target=target, value=value)):
                    self.store(target, self.values(value, env), env)
                case ast.Return(value=value):
                    self.slots[f"{scope}:return"].update(self.values(value, env))
                case ast.Call(func=fn):
                    callees = self.values(fn, env) | {_name(fn, names)}
                    self.calls.update(callees - {scope})
                    self.configparser_callbacks(callees)
                    self.invoke(node, callees, env)
                case ast.ExceptHandler(type=kind, name=name) if name:
                    env[name] = self.values(kind, env) | {_name(kind, names)}
                case ast.Attribute(ctx=ast.Load()):
                    self.values(node, env)

    def configparser_callbacks(self, callees: Values) -> None:
        for callee in callees - self.functions.keys():
            owner, _, name = callee.rpartition(".")
            if name == "read_string" and "configparser.ConfigParser" in self.bases.get(owner, ()):
                self.calls.add(f"{owner}.optionxform")
    def flow(self, scope: str, nodes: Sequence[ast.AST], names: Names) -> None:
        owner = scope.rpartition(".")[0]
        fn = self.functions.get(scope)
        env = self.scopes.get(owner if fn else scope, {}).copy()
        if fn:
            params = (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)
            for param in params:
                hint = names.get(param.arg, "")
                nominal = {hint} if hint in self.bases and not isinstance(param.annotation, ast.BinOp) else set()
                env[param.arg] = self.slots.get(f"{scope}:{param.arg}", set()) | nominal
            if owner in self.bases and params:
                env[params[0].arg] = {owner}
        self.scan(scope, nodes, env, names)
        self.scopes.setdefault(scope, {}).update(env)

def _references(mods: Sequence[ModuleSymbolIndex]) -> set[str]:
    evidence = _CallEvidence()
    for module in mods:
        evidence.index(module)
    scopes = [(name, tuple(_nodes(body)), env) for m in mods for name, body, env in _contexts(m)]
    old = -1
    while old != (count := sum(map(len, evidence.slots.values()))):
        old = count
        for scope in scopes:
            evidence.flow(*scope)
    return evidence.calls

def _tags(cls: ast.ClassDef | None, env: Names, member: str = "") -> set[str]:
    kinds = {_name(part, env) for part in cls.bases + cls.decorator_list} if cls else set()
    tags = {_tail(name) for name in kinds}
    tags -= {"Exception", "ValueError"} - {name.removeprefix("builtins.") for name in kinds}
    if member.startswith("visit_") and kinds & {"ast.NodeVisitor", "ast.NodeTransformer"}:
        tags.add("ast.NodeVisitor.visit_")
    return tags

def check_w002_zero_dead_organs(mods: Sequence[ModuleSymbolIndex]) -> Findings:
    used = _references(mods) | {_ORCHESTRATOR_API}
    exempt = {"dataclass", "Enum", "IntEnum", "StrEnum", "Protocol", "Exception", "ValueError",
              "ast.NodeVisitor.visit_"}
    return [_issue(m.rel_path, 2, fn, "No production call or callback", name)
            for m in mods if m.module_qualname.startswith(_ORGANS)
            for name, fn, cls in _functions(m.tree.body, m.module_qualname)
            if cls is not None or name == f"{m.module_qualname}.{fn.name}"
            if name not in used and not fn.name.startswith("_")
            if not _tags(cls, m.import_aliases, fn.name) & exempt]
def _pure(name: str, typed: frozenset[str]) -> bool:
    owner, _, method = name.rpartition(".")
    immutable = any(part in _IMMUTABLE for part in owner.split("."))
    return (immutable and method in _UPDATES) or (name in typed and method.startswith(_PURE))
def _discarded(node: ast.AST, env: Names, typed: frozenset[str]) -> str:
    match node:
        case ast.Expr(value=ast.Call(func=fn)) if _pure(name := _name(fn, env), typed):
            return name
    return ""
def _stub(node: ast.AST, env: Names) -> tuple[ast.AST, str] | None:
    match node:
        case ast.Lambda(body=(ast.Constant(value=bool()) | ast.Tuple()) as body) if all(
            isinstance(part, (ast.Constant, ast.Tuple, ast.Load)) for part in ast.walk(body)
        ):
            return node, "Constant placeholder lambda"
        case ast.Constant(value=str() as word) if any(tag in word for tag in _SENTINELS):
            return node, "Placeholder sentinel string"
        case ast.Raise(exc=exc) if _tail(_name(exc, env)) == "NotImplementedError":
            return node, "NotImplementedError placeholder"
        case ast.Assign(targets=[ast.Name(id="_")], value=ast.Attribute(value=receiver)) if (
            _tail(_name(receiver, env)) in _CONFIG_NAMES + _CONFIG_CLASSES):
            return node, "Dummy config read"
    return None
def _annotations(cls: ast.ClassDef) -> list[tuple[str, ast.AnnAssign]]:
    return [(n.target.id, n) for n in cls.body
            if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)]
def _registry(manifest: Path) -> dict[str, dict[str, list[str]]]:
    data = json.loads(manifest.read_bytes())
    if data.get("schema_version") in {"2.2.3-conflict-resolved", "2.2.4-wave-a-unblocked"}:
        legacy = task_validation._manifest_path(Path(__file__).resolve().parents[1], None)
        payload = legacy.read_bytes()
        if sha256(payload).hexdigest() != _LEGACY_SHA256:
            raise ValueError(f"Unexpected operational option registry bytes at {legacy}")
        data = json.loads(payload)
    registry = cast("dict[str, dict[str, dict[str, list[str]]]]", data["options_registry"])
    return registry.get("pointer_options", {}) | registry.get("ai_options", {})

def _quotient_injected(mods: Sequence[ModuleSymbolIndex]) -> bool:
    paths = {m.rel_path: m for m in mods}
    product = paths.get(_PRODUCT)
    orchestrator = paths.get("pythonstan/tcb_core/orchestrator.py")
    if product is None or orchestrator is None:
        return False
    owner = product.module_qualname + ".ConstantQuotientNormalizer"
    funcs = {name: fn for name, fn, _ in _functions(product.tree.body, product.module_qualname)}
    init = funcs.pop(owner + ".__init__", None)
    if init is None or not _quotient_consumed(init, funcs.values()):
        return False
    return any(_quotient_call(stmt, env, owner, init) for name, body, env in _contexts(orchestrator)
               if name.endswith(".AnalysisSession.__init__") for stmt in body)
def _quotient_consumed(init: _Fn, funcs: Iterable[_Fn]) -> bool:
    tests = (n.test for fn in funcs for n in _nodes(fn.body) if isinstance(n, ast.If))
    first = (n.values[0] if isinstance(n, ast.BoolOp) else n for n in tests)
    consumed = any(ast.unparse(n.comparators[0]) == "self._k_const_max" for n in first
                   if isinstance(n, ast.Compare) and len(n.comparators) == 1)
    return consumed and any(ast.unparse(n) == "self._k_const_max = k_const_max" for n in init.body)
def _quotient_call(stmt: ast.stmt, env: Names, owner: str, init: _Fn) -> bool:
    match stmt:
        case ast.Assign(targets=[ast.Attribute(ast.Name("self"), "norm")], value=ast.Call() as call):
            if _name(call.func, env) != owner:
                return False
            arg = _bound_arguments(call, init, 1).get("k_const_max")
            return (isinstance(arg, ast.Attribute) and arg.attr == _QUOTIENT
                    and _name(arg.value, env) == "pythonstan.tcb_core.options.PointerAnalysisOptions")
    return False
def _config_fields(m: ModuleSymbolIndex) -> Iterator[tuple[str, int]]:
    for cls in m.tree.body:
        if isinstance(cls, ast.ClassDef) and cls.name in _CONFIG_CLASSES:
            yield from ((key, n.lineno) for key, n in _annotations(cls))

def check_w005_config_liveness(mods: Sequence[ModuleSymbolIndex], manifest_path: Path) -> Findings:
    options = _registry(manifest_path)
    reads = {m.rel_path: task_validation.configuration_reads(_contexts(m), _CONFIG_NAMES + _CONFIG_CLASSES)
             for m in mods if Path(m.rel_path).stem not in ("config", "options")}
    fields = {name: (m.rel_path, line) for m in mods for name, line in _config_fields(m)}
    result = [WiringViolation("WIRING005", str(manifest_path), 1, k, "Missing declaration")
              for k in sorted(options.keys() - fields.keys())]
    if _QUOTIENT in options and _quotient_injected(mods):
        reads.setdefault(_PRODUCT, set()).add(_QUOTIENT)
    reads["any consumer"] = set().union(*reads.values())
    return result + [WiringViolation("WIRING005", path, line, key, f"No live read in {target}")
                     for key, (path, line) in fields.items()
                     for target in options.get(key, {}).get("expected_consumers", ["any consumer"])
                     if key not in reads.get(target, ())]

def _module_input(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    ops = ("load_python_ast", "load_module", "lower_module", "build_module")
    paths = ("path", "file", "filename", "file_path", "module_path")
    return _tail(_name(node.func, {})) in ops or any(ast.unparse(arg) in paths for arg in node.args)
def _drop(node: ast.AST, env: Names) -> tuple[ast.AST, str] | None:
    if isinstance(node, (ast.Try, ast.TryStar)) and any(map(_module_input, _nodes(node.body))):
        for handler in node.handlers:
            kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else (handler.type,)
            if any(_tail(_name(kind, env)) == "UnsupportedSyntaxFallbackError" for kind in kinds):
                return handler, "Module syntax fallback drops source"
    return None

def _scoped(mods: Sequence[ModuleSymbolIndex], index: Sequence[ModuleSymbolIndex]) -> Findings:
    typed = frozenset().union(*(m.non_none_functions for m in index))
    return [item for m in mods for item in _structural_rules(m, typed)]

def _structural_rules(m: ModuleSymbolIndex, typed: frozenset[str]) -> Iterator[WiringViolation]:
    stem = Path(m.rel_path).stem
    rules = [(4, _stub)]
    if stem in _DISPATCH:
        rules.append((1, _dispatch))
    if stem in ("orchestrator", "ast_loader", "tac_lowering", "ir_cfg_builder"):
        rules.append((6, _drop))
    local = {n: env for _, body, env in _contexts(m) for n in _nodes(body)}
    for n, env in local.items():
        if name := _discarded(n, env, typed):
            yield _issue(m.rel_path, 3, n, "Discarded pure return value", name)
    for n in ast.walk(m.tree):
        for code, rule in rules:
            if hit := rule(n, local.get(n, m.import_aliases)):
                yield _issue(m.rel_path, code, *hit)
    yield from _empty_functions(m)
def _empty_functions(m: ModuleSymbolIndex) -> Iterator[WiringViolation]:
    for name, fn, cls in _functions(m.tree.body, m.module_qualname):
        body = fn.body[int(ast.get_docstring(fn) is not None):]
        if len(body) == 1 and ast.unparse(body[0]) in ("pass", "..."):
            if "Protocol" not in _tags(cls, m.import_aliases):
                yield _issue(m.rel_path, 4, fn, "Empty concrete function", name)

def run_all_wiring_checks(repo_root: Path, manifest_path: Path) -> Findings:
    mods = index_production_package(repo_root)
    assert mods, "No production modules to audit"
    return (_scoped(mods, mods) + check_w005_config_liveness(mods, manifest_path)
            + check_w002_zero_dead_organs(mods))

def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--scoped-files", type=Path, nargs="+")
    mode.add_argument("--full-repo", action="store_true")
    parser.add_argument("--manifest", type=Path)
    args, root = parser.parse_args(argv), Path.cwd()
    try:
        if args.scoped_files:
            selected = [_index(root, (root / path).resolve()) for path in args.scoped_files]
            scoped = [m for m in selected if m.rel_path.startswith("pythonstan/")]
            issues = _scoped(scoped, index_production_package(root))
        else:
            manifest = task_validation._manifest_path(root, args.manifest)
            issues = run_all_wiring_checks(root, manifest)
    except (AssertionError, OSError, SyntaxError, ValueError, KeyError) as error:
        print(f"Wiring audit could not run: {error}", file=sys.stderr)
        return 1
    for item in sorted(issues, key=lambda v: (v.rel_path, v.line, v.rule_id, v.symbol, v.message)):
        print(f"{item.rel_path}:{item.line}: [{item.rule_id}] {item.symbol} {item.message}", file=sys.stderr)
    return int(bool(issues))

if __name__ == "__main__":
    raise SystemExit(main())
