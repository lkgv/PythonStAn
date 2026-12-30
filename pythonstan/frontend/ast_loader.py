"""Discover and parse Python source without running project code."""

from __future__ import annotations

import ast
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError

_EXCLUDED_DIRS: Final = (
    ".git",
    ".hg",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    ".tox",
)


@dataclass(frozen=True, slots=True)
class LoadedSourceFile:
    """Raw source identity and the parsed AST exposed for read-only use."""

    file_path: str
    module_qualname: str
    source_code: str
    source_sha256: str
    ast_tree: ast.Module


def discover_project_py_files(
    project_root: str, exclude_dirs: tuple[str, ...] = _EXCLUDED_DIRS
) -> tuple[str, ...]:
    """Find Python files under the root while excluding symlinks and hidden directories.

    Args:
        project_root: Directory to scan recursively.
        exclude_dirs: Directory names to prune at every level.

    Returns:
        Absolute normalized Python file paths in ascending order.
    """
    paths: list[str] = []
    for directory, dirs, filenames in os.walk(Path(project_root).resolve(), followlinks=False):
        parent = Path(directory)
        dirs[:] = [name for name in dirs if name not in exclude_dirs and not name.startswith(".")]
        for filename in filenames:
            path = parent / filename
            if path.suffix == ".py" and not path.is_symlink():
                paths.append(str(path))
    return tuple(sorted(paths))


def load_python_ast(file_path: str, module_qualname: str) -> LoadedSourceFile:
    """Decode and parse one file, preserving the SHA-256 of its original bytes.

    Args:
        file_path: Source path to read.
        module_qualname: Qualified module name supplied by the caller.

    Returns:
        Source identity and parsed module AST.

    Raises:
        FrontendSyntaxIsolationError: The decoded source could not be parsed.
        OSError: The source file could not be read.
    """
    raw = Path(file_path).read_bytes()
    source_sha256 = hashlib.sha256(raw).hexdigest()
    try:
        source = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = raw.decode("latin-1")
    try:
        tree = ast.parse(source, filename=file_path)
    except (SyntaxError, ValueError) as error:
        raise FrontendSyntaxIsolationError("SYNTAX_ERROR", file_path, str(error)) from error
    return LoadedSourceFile(file_path, module_qualname, source, source_sha256, tree)
