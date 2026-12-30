"""The production lens cannot authenticate files excluded from that lens."""

import json

import pytest
from scripts.v31.input_audit import files, require_tree

from pythonstan.frontend.semantic_index_v31 import Lens


def source(tmp_path):
    root = tmp_path / "project"
    folder = root / "tests"
    folder.mkdir(parents=True)
    (root / "code.py").write_text("def one(): return 1\n")
    test = folder / "test_code.py"
    test.write_text("from code import one\ndef test_one(): assert one()==1\n")
    manifest = tmp_path / "inputs.json"
    manifest.write_text(json.dumps({"15": {"files": files(root)}}))
    return root, test, manifest


@pytest.mark.parametrize("change", ["extra", "missing", "changed", "replace_test_by_alias"])
def test_same_production_digest_cannot_authorize_a_different_test_tree(tmp_path, change):
    root, test, receipt = source(tmp_path)
    before = Lens(root).digest
    require_tree(15, root, receipt)
    if change == "extra":
        test.with_name("test_other.py").write_text("pass\n")
    if change == "missing":
        test.unlink()
    if change == "changed":
        test.write_text("raise Exception\n")
    if change == "replace_test_by_alias":
        outside = tmp_path / "fixture.py"
        test.rename(outside)
        test.symlink_to(outside)
    assert before == Lens(root).digest
    with pytest.raises(ValueError):
        require_tree(15, root, receipt)


def test_non_source_note_does_not_change_source_population(tmp_path):
    root, _, receipt = source(tmp_path)
    (root / "LICENSE").write_text("example\n")
    require_tree(15, root, receipt)
    old = root / "code.py"
    old.write_text("def one(): return 2\n")
    with pytest.raises(ValueError, match="changed"):
        require_tree(15, root, receipt)


def test_no_empty_project(tmp_path):
    with pytest.raises(ValueError, match="Empty"):
        files(tmp_path)
