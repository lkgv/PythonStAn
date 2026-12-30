"""Read repository standard-library declarations as syntax only."""

from __future__ import annotations

import ast
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from pythonstan.tcb_core.global_base.builtin_summaries import (
    BuiltinSummaryRegistry,
    BuiltinSummaryRule,
    find_builtin_declaration,
)
from pythonstan.tcb_core.options import PointerAnalysisOptions, StdlibSummaryTier


@dataclass(frozen=True, slots=True)
class StubSignature:
    """The positional and keyword binding shape recorded in a stub."""

    positional_only: tuple[str, ...]
    positional_or_keyword: tuple[str, ...]
    required_positional: int
    keyword_only: tuple[tuple[str, bool], ...]
    vararg: str | None
    kwarg: str | None


@dataclass(frozen=True, slots=True)
class StubCallable:
    """A signature and lexical return hints, which are never closure proofs."""

    qualname: str
    signature: StubSignature
    returns_annotation: str | None
    return_constructors: tuple[str, ...]
    is_async: bool


@dataclass(frozen=True, slots=True)
class StubClass:
    """A class declaration and the resolved written base names."""

    qualname: str
    bases: tuple[str, ...]


StubSymbol = StubCallable | StubClass


@dataclass(frozen=True, slots=True)
class StdlibStubCatalog:
    """Immutable tier-specific transfer declarations and stub signatures."""

    tier: StdlibSummaryTier
    modules: frozenset[str]
    stub_modules: frozenset[str]
    rules: Mapping[str, BuiltinSummaryRule]
    symbols: Mapping[str, StubSymbol]

    def __post_init__(self) -> None:
        """Take private ownership of the immutable maps."""
        object.__setattr__(self, "rules", MappingProxyType(dict(self.rules)))
        object.__setattr__(self, "symbols", MappingProxyType(dict(self.symbols)))

    def lookup(self, qualname: str) -> BuiltinSummaryRule | StubSymbol | None:
        """Prefer a curated transfer over the stub with the same spelling."""
        rule = find_builtin_declaration(self.rules, qualname)
        return rule if rule is not None else self.lookup_stub(qualname)

    def lookup_rule(
        self, qualname: str, *, external_identity_verified: bool
    ) -> BuiltinSummaryRule | None:
        """Provide a rule after resolution has verified the external symbol's identity."""
        return (
            find_builtin_declaration(self.rules, qualname) if external_identity_verified else None
        )

    def lookup_stub(self, qualname: str) -> StubSymbol | None:
        """Find a declaration or follow a known single-inheritance chain."""
        direct = self.symbols.get(qualname)
        if direct is not None:
            return direct
        owner, _, member = qualname.rpartition(".")
        visited: set[str] = set()
        while owner not in visited:
            visited.add(owner)
            cls = self.symbols.get(owner)
            if not isinstance(cls, StubClass) or len(cls.bases) != 1:
                break
            owner = cls.bases[0]
            declaration = self.symbols.get(f"{owner}.{member}")
            if declaration is not None:
                return declaration
        return None


_BUILTIN_TYPES = frozenset(
    {
        "bool",
        "bytes",
        "bytearray",
        "complex",
        "dict",
        "float",
        "frozenset",
        "int",
        "list",
        "object",
        "set",
        "str",
        "tuple",
        "type",
        "Exception",
        "OSError",
        "TypeError",
        "ValueError",
        "RuntimeError",
    }
)
_BUILTIN_RECEIVERS = frozenset({"dict", "list", "set"})
_DEFAULT_ROOT = Path(__file__).resolve().parents[3] / "stubs" / "stdlib"
_Function = ast.FunctionDef | ast.AsyncFunctionDef
_Snapshot = tuple[tuple[str, str, bytes], ...]


def _dotted(expr: ast.expr) -> str | None:
    match expr:
        case ast.Name(id=name):
            return name
        case ast.Attribute(value=base, attr=attr):
            owner = _dotted(base)
            return f"{owner}.{attr}" if owner is not None else None
    return None


def _import_module(module: str, is_package: bool, source: str | None, level: int) -> str | None:
    if level == 0:
        return source
    parts = module.split(".")
    package = parts if is_package else parts[:-1]
    if not 1 <= level <= len(package):
        return None
    parent = ".".join(package[: len(package) - level + 1])
    return f"{parent}.{source}" if source else parent


def _bindings(module: str, is_package: bool, body: Sequence[ast.stmt]) -> dict[str, str]:
    names = {}
    for node in body:
        match node:
            case ast.ClassDef(name=name):
                names[name] = f"{module}.{name}"
            case ast.Import(names=items):
                for alias in items:
                    root = alias.name.partition(".")[0]
                    names[alias.asname or root] = alias.name if alias.asname else root
            case ast.ImportFrom(module=source, level=level, names=items):
                imported = _import_module(module, is_package, source, level)
                if imported is None:
                    continue
                for alias in items:
                    if alias.name != "*":
                        names[alias.asname or alias.name] = f"{imported}.{alias.name}"
    return names


def _qualified(expr: ast.expr, names: Mapping[str, str]) -> str | None:
    written = _dotted(expr)
    if written is None:
        return None
    root, sep, tail = written.partition(".")
    if root in names:
        return f"{names[root]}{sep}{tail}"
    return f"builtins.{written}" if root in _BUILTIN_TYPES else written


def _signature(args: ast.arguments) -> StubSignature:
    return StubSignature(
        tuple(item.arg for item in args.posonlyargs),
        tuple(item.arg for item in args.args),
        len(args.posonlyargs) + len(args.args) - len(args.defaults),
        tuple(
            (item.arg, default is None)
            for item, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)
        ),
        args.vararg.arg if args.vararg is not None else None,
        args.kwarg.arg if args.kwarg is not None else None,
    )


def _body_nodes(body: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(reversed(body))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            pending.extend(ast.iter_child_nodes(node))


def _shadowed(node: _Function, body: Sequence[ast.AST]) -> set[str]:
    names = {arg.arg for arg in ast.iter_child_nodes(node.args) if isinstance(arg, ast.arg)}
    for item in body:
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Store):
            names.add(item.id)
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(item.name)
        if isinstance(item, ast.Import | ast.ImportFrom):
            names.update(alias.asname or alias.name.partition(".")[0] for alias in item.names)
    return names


def _callable(
    name: str, node: _Function, bindings: Mapping[str, str], classes: frozenset[str]
) -> StubCallable:
    body = tuple(_body_nodes(node.body))
    shadowed = _shadowed(node, body)
    constructors = {
        result
        for item in body
        if isinstance(item, ast.Return)
        and isinstance(item.value, ast.Call)
        and (written := _dotted(item.value.func)) is not None
        and written.partition(".")[0] not in shadowed
        and (result := _qualified(item.value.func, bindings)) is not None
        and result in classes
    }
    annotation = ast.unparse(node.returns) if node.returns is not None else None
    return StubCallable(
        name,
        _signature(node.args),
        annotation,
        tuple(sorted(constructors)),
        isinstance(node, ast.AsyncFunctionDef),
    )


def _declarations(
    scope: str, body: Sequence[ast.stmt], bindings: Mapping[str, str], classes: frozenset[str]
) -> Iterator[StubSymbol]:
    for node in body:
        match node:
            case ast.ClassDef(name=name, bases=bases):
                owner = f"{scope}.{name}"
                base_names = tuple(
                    _qualified(base, bindings) or ast.unparse(base) for base in bases
                )
                yield StubClass(owner, base_names)
                yield from _declarations(owner, node.body, bindings, classes)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                yield _callable(f"{scope}.{name}", node, bindings, classes)


def _class_names(scope: str, body: Sequence[ast.stmt]) -> Iterator[str]:
    for node in body:
        if isinstance(node, ast.ClassDef):
            owner = f"{scope}.{node.name}"
            yield owner
            yield from _class_names(owner, node.body)


def _module_name(path: Path) -> str:
    parts = path.with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts or any(not part.isidentifier() for part in parts):
        raise ValueError(f"Invalid standard-library stub path: {path}")
    return ".".join(parts)


def _snapshot(root: Path) -> _Snapshot:
    if root.is_symlink():
        raise ValueError(f"Standard-library stub directory must be a real directory: {root}")
    if not root.is_dir():
        raise FileNotFoundError(f"Standard-library stub directory is unavailable: {root}")
    contents = {}
    for path in sorted(root.rglob("*.py")):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Standard-library stub must be a regular source file: {path}")
        relative = path.relative_to(root)
        module = _module_name(relative)
        if module in contents:
            raise ValueError(f"Multiple standard-library stubs for {module}")
        contents[module] = (module, relative.as_posix(), path.read_bytes())
    return tuple(contents.values())


@lru_cache(maxsize=8)
def _catalog(tier: StdlibSummaryTier, snapshot: _Snapshot) -> StdlibStubCatalog:
    rules = BuiltinSummaryRegistry(tier).declarations()
    modules = {
        "builtins" if (part := name.partition(".")[0]) in _BUILTIN_RECEIVERS else part
        for name in rules
    }
    symbols = {}
    trees = tuple(
        (module, Path(path).name == "__init__.py", ast.parse(source, filename=path))
        for module, path, source in snapshot
    )
    classes = frozenset(
        name for module, _, tree in trees for name in _class_names(module, tree.body)
    ) | frozenset(f"builtins.{name}" for name in _BUILTIN_TYPES)
    for module, is_package, tree in trees:
        bindings = _bindings(module, is_package, tree.body)
        for symbol in _declarations(module, tree.body, bindings, classes):
            symbols[symbol.qualname] = symbol
    stub_modules = frozenset(module for module, _, _ in snapshot)
    return StdlibStubCatalog(tier, frozenset(modules) | stub_modules, stub_modules, rules, symbols)


def _catalog_for_tier(tier: StdlibSummaryTier, root: Path | None) -> StdlibStubCatalog:
    if not isinstance(tier, StdlibSummaryTier):
        raise TypeError("Standard-library summaries require a StdlibSummaryTier")
    snapshot = (
        _snapshot(root or _DEFAULT_ROOT) if tier is StdlibSummaryTier.TIER2_WITH_STUBS else ()
    )
    return _catalog(tier, snapshot)


def load_stdlib_stub_catalog(
    selection: PointerAnalysisOptions | StdlibSummaryTier, *, root: Path | None = None
) -> StdlibStubCatalog:
    """Load the selected tier from curated rules and a content-addressed AST snapshot."""
    return _catalog_for_tier(
        selection.stdlib_summary_tier
        if isinstance(selection, PointerAnalysisOptions)
        else selection,
        root,
    )
