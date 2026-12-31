"""No suffix-based aliasing of nested classes across test modules."""

import importlib
import sys
from dataclasses import replace

import pytest

SOURCE = """
import sys
def sample(probe, files, hide=False):
    class Local:
        def method(self): return "ok"

    value = Local
    if hide: Local = type("Other", (), {})
    return probe(value, files, frame=sys._getframe()), value

def empty(probe, files):
    class Empty: pass
    return probe(Empty, files, frame=sys._getframe())

def inspect_other(probe, files, Local):
    return probe(Local, files, frame=sys._getframe())
"""


@pytest.fixture
def sample(tmp_path, monkeypatch):
    mod = "test_origin_module"
    path = tmp_path / (mod + ".py")
    path.write_text(SOURCE)
    assert mod not in sys.modules
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        yield importlib.import_module(mod), {str(path): "tests." + mod}
    finally:
        sys.modules.pop(mod, None)


def test_lexical_class_with_code_and_binding(sample):
    from pythonstan.clients_and_eval.runtime_identity import observe

    module, files = sample
    mark, cls = module.sample(observe, files)
    assert mark.file_label == "tests.test_origin_module.sample.<locals>.Local"
    assert mark.match_class("builtins.type[" + mark.file_label + "]")
    assert mark.match_class("builtins.type[" + mark.class_name + "]")
    assert not mark.match_class("builtins.type[other." + mark.class_name + "]")
    assert not observe(cls, files).file_label
    assert not module.inspect_other(observe, files, cls).file_label
    assert not module.sample(observe, files, True)[0].file_label


def test_no_alias_without_path_and_code(sample):
    from pythonstan.clients_and_eval.runtime_identity import observe

    module, files = sample
    assert not module.sample(observe, {})[0].file_label
    assert not module.sample(observe, {module.__file__: "pkg." + module.__name__})[0].file_label
    assert not module.empty(observe, files).file_label

    def forged(value, files, frame):
        value.method = lambda: None
        return observe(value, files, frame=frame)

    assert not module.sample(forged, files)[0].file_label


def test_reject_mismatched_outer_qualname(sample):
    from pythonstan.clients_and_eval.runtime_identity import observe

    module, files = sample
    proof = module.sample(observe, files)[0]
    qualified = "builtins.type[" + proof.file_label + "]"
    assert not replace(proof, resolution="unresolved").match_class(qualified)
    assert not replace(proof, class_name=proof.class_name.replace("sample", "other")).match_class(
        qualified
    )
    assert not replace(proof, file_label="").match_class(qualified)
