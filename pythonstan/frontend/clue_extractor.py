"""Extract untrusted annotation and configuration text from static inputs."""

from __future__ import annotations

import ast
import configparser
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeAlias, cast

import yaml

from pythonstan.frontend.ast_loader import LoadedSourceFile

_MAX_CONFIG_BYTES: Final = 2 * 1024 * 1024
_CONFIG_FILENAMES: Final = frozenset({"pyproject.toml", "setup.cfg"})
_CONFIG_SUFFIXES: Final = frozenset({".ini", ".json", ".yaml", ".yml", ".toml", ".cfg"})
_ConfigKey: TypeAlias = str | int | float | bool | None
_ConfigNode: TypeAlias = "_ConfigKey | dict[_ConfigKey, _ConfigNode] | list[_ConfigNode]"


@dataclass(frozen=True, slots=True)
class TypeHintClue:
    """A source annotation preserved as text for an untrusted consumer."""

    module_qualname: str
    scope_qualname: str
    target_name: str
    raw_annotation_str: str
    line: int


@dataclass(frozen=True, slots=True)
class ConfigEntryClue:
    """A string clue and its source, with line zero for unavailable positions."""

    source_file: str
    key_path: str
    literal_value: str
    line: int


@dataclass(frozen=True, slots=True)
class UntrustedClueBundle:
    """An immutable bundle of extracted text and its content digest."""

    type_hints: tuple[TypeHintClue, ...]
    config_entries: tuple[ConfigEntryClue, ...]
    bundle_sha256: str


class _CasePreservingConfigParser(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        """Keep configuration key spelling as written in the source."""
        return optionstr


def _nested_scope(parent: str, parent_is_function: bool, name: str) -> str:
    if parent == "<module>":
        return name
    separator = ".<locals>." if parent_is_function else "."
    return f"{parent}{separator}{name}"


def _annotation(node: ast.AST) -> tuple[str, ast.expr] | None:
    if isinstance(node, ast.AnnAssign):
        return ast.unparse(node.target), node.annotation
    if isinstance(node, ast.arg) and node.annotation is not None:
        return node.arg, node.annotation
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
        return "<return>", node.returns
    return None


def _env_lookup(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    receiver = node.func.value
    if node.func.attr == "getenv":
        return isinstance(receiver, ast.Name) and receiver.id == "os"
    return (
        node.func.attr in {"get", "setdefault"}
        and isinstance(receiver, ast.Attribute)
        and receiver.attr == "environ"
        and isinstance(receiver.value, ast.Name)
        and receiver.value.id == "os"
    )


def _str_const(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _extract_dict_clues(
    prefix: str, expr: ast.expr, file_path: str, out: list[ConfigEntryClue], depth: int = 0
) -> None:
    if depth > 4 or not isinstance(expr, ast.Dict):
        return
    for k_node, v_node in zip(expr.keys, expr.values, strict=False):
        key_str = _str_const(k_node)
        if key_str is None or v_node is None:
            continue
        sub_key = f"{prefix}.{key_str}" if prefix else key_str
        if isinstance(v_node, ast.Constant) and isinstance(v_node.value, str) and v_node.value:
            out.append(ConfigEntryClue(file_path, sub_key, v_node.value, v_node.lineno))
        elif isinstance(v_node, ast.Dict):
            _extract_dict_clues(sub_key, v_node, file_path, out, depth + 1)


def _string_argument(call: ast.Call, index: int, name: str) -> str | None:
    expr = (
        call.args[index]
        if len(call.args) > index
        else next((kw.value for kw in call.keywords if kw.arg == name), None)
    )
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    return None


def _env_clue(node: ast.Call, file_path: str) -> ConfigEntryClue | None:
    if not _env_lookup(node):
        return None
    name = _string_argument(node, 0, "key")
    default = _string_argument(node, 1, "default")
    if name is None or default is None:
        return None
    return ConfigEntryClue(file_path, name, default, node.lineno)


def _advance_scope(node: ast.AST, scope: str, in_function: bool) -> tuple[str, bool]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return _nested_scope(scope, in_function, node.name), not isinstance(node, ast.ClassDef)
    if isinstance(node, ast.Lambda):
        return _nested_scope(scope, in_function, "<lambda>"), True
    return scope, in_function


def _is_config_target(name: str) -> bool:
    lowered = name.lower()
    return name.isupper() or "setting" in lowered or "config" in lowered


def _collect_node_settings(
    node: ast.AST, scope: str, file_path: str, settings: list[ConfigEntryClue]
) -> None:
    if isinstance(node, ast.Call):
        if (clue := _env_clue(node, file_path)) is not None:
            settings.append(clue)
    elif scope == "<module>" and isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
        for tgt in node.targets:
            if isinstance(tgt, ast.Name) and _is_config_target(tgt.id):
                _extract_dict_clues(tgt.id, node.value, file_path, settings)


def extract_ast_type_clues(
    loaded: LoadedSourceFile,
) -> tuple[tuple[TypeHintClue, ...], tuple[ConfigEntryClue, ...]]:
    """Collect annotation and environment-default strings without modifying the tree."""
    hints: list[TypeHintClue] = []
    settings: list[ConfigEntryClue] = []
    stack: list[tuple[ast.AST, str, bool]] = [(loaded.ast_tree, "<module>", False)]
    while stack:
        node, scope, in_function = stack.pop()
        scope, in_function = _advance_scope(node, scope, in_function)
        if (annotation := _annotation(node)) is not None:
            target, expr = annotation
            hints.append(
                TypeHintClue(loaded.module_qualname, scope, target, ast.unparse(expr), expr.lineno)
            )
        _collect_node_settings(node, scope, loaded.file_path, settings)
        stack.extend(
            (child, scope, in_function) for child in reversed(list(ast.iter_child_nodes(node)))
        )
    return tuple(sorted(hints, key=lambda hint: hint.line)), tuple(
        sorted(settings, key=lambda entry: entry.line)
    )


def _list_entries(directory: Path) -> tuple[Path, ...]:
    try:
        return tuple(sorted(directory.iterdir()))
    except OSError:
        return ()


def _config_paths(root: Path) -> tuple[Path, ...]:
    top = _list_entries(root)
    children = (
        entry
        for directory in top
        if not directory.is_symlink() and not directory.name.startswith(".") and directory.is_dir()
        for entry in _list_entries(directory)
    )
    return tuple(
        path
        for path in sorted((*top, *children))
        if (path.name in _CONFIG_FILENAMES or path.suffix.lower() in _CONFIG_SUFFIXES)
        and not path.is_symlink()
        and path.is_file()
    )


def _parse_config(path: Path, text: str) -> _ConfigNode:
    suffix = path.suffix.lower()
    if path.name == "pyproject.toml" or suffix == ".toml":
        return cast("_ConfigNode", tomllib.loads(text))
    if suffix == ".json":
        return cast("_ConfigNode", json.loads(text))
    if suffix in {".yaml", ".yml"}:
        return cast("_ConfigNode", yaml.safe_load(text))
    parser = _CasePreservingConfigParser(
        default_section="", interpolation=None, inline_comment_prefixes=("#", ";")
    )
    parser.read_string(text, source=str(path))
    sections: dict[_ConfigKey, _ConfigNode] = {
        section: dict(parser.items(section, raw=True)) for section in parser.sections()
    }
    return sections


def _child_entries(node: _ConfigNode, key: str) -> tuple[tuple[_ConfigNode, str], ...]:
    if isinstance(node, dict):
        prefix = f"{key}." if key else ""
        return tuple(
            (child, prefix + field) for field, child in node.items() if isinstance(field, str)
        )
    if isinstance(node, list):
        return tuple((child, f"{key}[{index}]") for index, child in enumerate(node))
    return ()


def _flatten_config(node: _ConfigNode, path: Path, max_visits: int) -> tuple[ConfigEntryClue, ...]:
    stack: list[tuple[_ConfigNode, str, tuple[_ConfigNode, ...]]] = [(node, "", ())]
    entries: list[ConfigEntryClue] = []
    # YAML aliases can reintroduce ancestor nodes and multiply the number of paths.
    for _ in range(max_visits):
        if not stack:
            break
        value, key, parents = stack.pop()
        if isinstance(value, str) and key:
            entries.append(ConfigEntryClue(str(path), key, value, 0))
        elif not any(value is parent for parent in parents):
            children = _child_entries(value, key)
            stack.extend((child, field, (*parents, value)) for child, field in reversed(children))
    return () if stack else tuple(entries)


def _read_config(path: Path) -> tuple[ConfigEntryClue, ...]:
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_CONFIG_BYTES + 1)
        if len(data) > _MAX_CONFIG_BYTES:
            return ()
        node = _parse_config(path, data.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError, configparser.Error, yaml.YAMLError):
        return ()
    return _flatten_config(node, path, len(data) + 1)


def parse_static_config_files(project_root: str) -> tuple[ConfigEntryClue, ...]:
    """Collect string leaves from supported root and immediate-child config files."""
    root = Path(project_root).resolve()
    entries = [entry for path in _config_paths(root) for entry in _read_config(path)]
    return tuple(sorted(entries, key=lambda entry: (entry.source_file, entry.key_path)))
