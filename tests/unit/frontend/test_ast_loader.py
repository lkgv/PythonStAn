"""Check deterministic source discovery, identity, and syntax isolation."""

from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import pytest

from pythonstan.frontend.ast_loader import discover_project_py_files, load_python_ast
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError


def test_discovery_filters_hidden_excluded_and_symlink_paths(tmp_path: Path) -> None:
    """Avoid recursive links and preserve absolute lexicographic source order."""
    for name in ("pkg", ".hidden", "build", "custom"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "module.py").touch()
    (tmp_path / "pkg" / "loop").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "link.py").symlink_to(tmp_path / "pkg" / "module.py")
    (tmp_path / "a.py").touch()
    (tmp_path / "README.md").touch()
    assert discover_project_py_files(str(tmp_path)) == tuple(
        str(tmp_path / name) for name in ("a.py", "custom/module.py", "pkg/module.py")
    )
    assert discover_project_py_files(str(tmp_path), ("build", "custom")) == tuple(
        str(tmp_path / name) for name in ("a.py", "pkg/module.py")
    )
    assert discover_project_py_files(str(tmp_path / "absent")) == ()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "latin-1"])
def test_load_preserves_byte_digest_across_encodings(tmp_path: Path, encoding: str) -> None:
    """Hash original bytes before decoding source in either supported encoding."""
    path = tmp_path / "good.py"
    source = "name = 'café'\n"
    raw = source.encode(encoding)
    path.write_bytes(raw)
    loaded = load_python_ast(str(path), "sample.good")
    assert loaded.file_path == str(path)
    assert loaded.module_qualname == "sample.good"
    assert loaded.source_code == source
    assert loaded.source_sha256 == hashlib.sha256(raw).hexdigest()
    assert ast.dump(loaded.ast_tree) == ast.dump(ast.parse(source))


@pytest.mark.parametrize("invalid", ["def broken(:\n", "\0"])
def test_corrupt_module_does_not_change_neighbor_load(tmp_path: Path, invalid: str) -> None:
    """Isolate each parse failure and still load its valid neighbor."""
    bad = tmp_path / "bad.py"
    good = tmp_path / "good.py"
    bad.write_text(invalid, encoding="utf-8")
    good.write_text("answer = 42\n", encoding="utf-8")
    assert discover_project_py_files(str(tmp_path)) == (str(bad), str(good))
    with pytest.raises(FrontendSyntaxIsolationError) as caught:
        load_python_ast(str(bad), "bad")
    assert caught.value.code == "SYNTAX_ERROR"
    assert caught.value.location == str(bad)
    assert load_python_ast(str(good), "good").ast_tree.body
