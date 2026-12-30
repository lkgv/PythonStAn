"""Check read-only hints, static config flattening, and malformed config isolation."""

from __future__ import annotations

import ast
import json
import shlex
from pathlib import Path
from textwrap import dedent
from typing import BinaryIO, Literal

import pytest

from pythonstan.frontend.ast_loader import load_python_ast
from pythonstan.frontend.clue_extractor import (
    ConfigEntryClue,
    TypeHintClue,
    UntrustedClueBundle,
    extract_ast_type_clues,
    parse_static_config_files,
)


def _write(root: Path, name: str, source: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dedent(source).lstrip("\n"), encoding="utf-8")
    return path


def test_annotation_clues_preserve_source_ast(tmp_path: Path) -> None:
    """Retain annotation text with Python lexical scope and line provenance."""
    path = _write(
        tmp_path,
        "p.py",
        """
        x: MyPlugin
        class Owner:
            field: int
            async def method(self, arg: str) -> bytes:
                def nested(value: int):
                    item: list[str]
        """,
    )
    loaded = load_python_ast(str(path), "pkg.p")
    before = ast.dump(loaded.ast_tree, include_attributes=True)
    hints, settings = extract_ast_type_clues(loaded)
    assert ast.dump(loaded.ast_tree, include_attributes=True) == before
    assert settings == ()
    assert set(hints) == {
        TypeHintClue("pkg.p", "<module>", "x", "MyPlugin", 1),
        TypeHintClue("pkg.p", "Owner", "field", "int", 3),
        TypeHintClue("pkg.p", "Owner.method", "arg", "str", 4),
        TypeHintClue("pkg.p", "Owner.method", "<return>", "bytes", 4),
        TypeHintClue("pkg.p", "Owner.method.<locals>.nested", "value", "int", 5),
        TypeHintClue("pkg.p", "Owner.method.<locals>.nested", "item", "list[str]", 6),
    }
    assert UntrustedClueBundle(hints, settings, "digest").type_hints == hints


def test_environment_calls_require_string_key_and_default(tmp_path: Path) -> None:
    """Recognize exact os lookups while leaving other calls and dynamic values out."""
    path = _write(
        tmp_path,
        "p.py",
        """
        os.getenv('BACKEND', 'local')
        os.environ.get('REGION', default='west')
        f = lambda: os.getenv(key='MODE', default='dry')
        getenv('A', 'x')
        other.getenv('B', 'x')
        os.time('C', 'x')
        os.get('D', 'x')
        os.something.get('E', 'x')
        make().environ.get('F', 'x')
        other.environ.get('G', 'x')
        os.getenv('H')
        os.getenv(variable, 'Y')
        os.getenv('K', 123)
        """,
    )
    _, settings = extract_ast_type_clues(load_python_ast(str(path), "p"))
    assert settings == (
        ConfigEntryClue(str(path), "BACKEND", "local", 1),
        ConfigEntryClue(str(path), "REGION", "west", 2),
        ConfigEntryClue(str(path), "MODE", "dry", 3),
    )


def test_configs_read_supported_formats_and_only_first_two_levels(tmp_path: Path) -> None:
    """Preserve flattened string leaves while ignoring comments and unrelated files."""
    project = _write(tmp_path, "pyproject.toml", '[tool.pkg] \nClass = "Plugin" # comment')
    ini = _write(tmp_path, "settings.ini", "[Paths]\nClass=Config ; comment\n[DEFAULT]\nX=base")
    cfg = _write(tmp_path, "setup.cfg", "[metadata]\nname = sample")
    js = _write(tmp_path, "sub/data.json", '{"plugins": ["plug", false], "number": 3}')
    yml = _write(tmp_path, "sub/settings.yml", "toplevel: {backend: Package}\n42: ignored")
    for ignored in ("sub/deep/settings.json", ".hidden/config.json", "other.toml"):
        _write(tmp_path, ignored, '{"ignored": "because path"}')
    _write(tmp_path, "sub/empty.yaml", "")
    (tmp_path / "alias.json").symlink_to(js)
    (tmp_path / "sub" / "directory.json").mkdir()
    assert parse_static_config_files(str(tmp_path)) == (
        ConfigEntryClue(str(project), "tool.pkg.Class", "Plugin", 0),
        ConfigEntryClue(str(ini), "DEFAULT.X", "base", 0),
        ConfigEntryClue(str(ini), "Paths.Class", "Config", 0),
        ConfigEntryClue(str(cfg), "metadata.name", "sample", 0),
        ConfigEntryClue(str(js), "plugins[0]", "plug", 0),
        ConfigEntryClue(str(yml), "toplevel.backend", "Package", 0),
    )


def test_unsafe_oversized_and_malformed_configs_are_isolated(tmp_path: Path) -> None:
    """Reject executable YAML tags and retain neighboring safe string leaves."""
    marker = tmp_path / "tag_was_executed"
    command = json.dumps(f"touch {shlex.quote(str(marker))}")
    _write(tmp_path, "evil.yaml", f"run: !!python/object/apply:os.system [{command}]")
    _write(tmp_path, "malformed.json", '{"missing"')
    _write(tmp_path, "broken.ini", "unsectioned=value")
    _write(tmp_path, "big.json", '"' + "X" * (2 * 1024 * 1024) + '"')
    (tmp_path / "invalid.yaml").write_bytes(b"\xff")
    expansion = "start: &v0 [clue, clue]\n"
    expansion += "".join(f"v{i}: &v{i} [*v{i - 1}, *v{i - 1}]\n" for i in range(1, 16))
    _write(tmp_path, "expanded.yaml", expansion)
    valid = _write(tmp_path, "valid.yaml", "cycle: &loop [*loop]\nvalid: works")
    assert parse_static_config_files(str(tmp_path)) == (
        ConfigEntryClue(str(valid), "valid", "works", 0),
    )
    assert not marker.exists()
    assert parse_static_config_files(str(tmp_path / "nonexistent")) == ()


def test_config_read_failure_does_not_abort_later_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recover when a previously discovered file disappears before reading."""
    gone = _write(tmp_path, "a.json", '{"a": "b"}')
    _write(tmp_path, "z.json", '{"z": "ok"}')
    original_open = Path.open

    def open_after_removal(path: Path, mode: Literal["rb"]) -> BinaryIO:
        if path == gone:
            raise FileNotFoundError(path)
        return original_open(path, mode)

    monkeypatch.setattr(Path, "open", open_after_removal)
    assert parse_static_config_files(str(tmp_path)) == (
        ConfigEntryClue(str(tmp_path / "z.json"), "z", "ok", 0),
    )
