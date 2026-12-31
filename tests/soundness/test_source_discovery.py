"""Extra discovery paths must not rerank the locked first-page proposal panel."""

from pathlib import Path

import pytest

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.untrusted_llm.investigate_v31 import Investigator


def source(path: Path, exports, setup=""):
    pkg = path / "pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from .base import *\n" + setup)
    (pkg / "base.py").write_text(
        "class Base:\n    def check_item(self): pass\n" + exports + "\n"
    )
    (pkg / "leaf.py").write_text(
        "from pkg import Base\nclass Leaf(Base):\n    def check_this(self): pass\n"
    )
    return Lens(path)


def test_lookup_through_explicit_star_exports(tmp_path):
    lens = source(tmp_path, "__all__ = ('Base',)")
    inv = Investigator(lens, ())
    old = lens.ancestry("pkg.leaf.Leaf")
    assert inv.lookup(["find_subclasses", "pkg.base.Base"]) == ("pkg.leaf.Leaf",)
    assert inv.lookup(["find_subclasses", "pkg.base.Base", "check_this"]) == ("pkg.leaf.Leaf.check_this",)
    assert inv.lookup(["lookup_mro_prefix", "pkg.leaf.Leaf", "check_"]) == (
        "pkg.base.Base.check_item", "pkg.leaf.Leaf.check_this",
    )
    assert old == lens.ancestry("pkg.leaf.Leaf") and "pkg.base.Base" not in old


@pytest.mark.parametrize("exports", [
    "", "__all__ = ('Other',)", "__all__ = dynamic()", "__all__ = [unknown]",
    "__all__ = ['Base']\n__all__ = []",
])
def test_no_guess_on_missing_or_unknown_all(tmp_path, exports):
    lens = source(tmp_path, exports)
    assert not lens.find_subclasses("pkg.base.Base")


def test_ambiguous_exports_and_cycles_stop(tmp_path):
    (tmp_path / "extra.py").write_text("class Base: pass\n__all__ = ['Base']\n")
    lens = source(tmp_path, "__all__ = ['Base']", "from extra import *\n")
    assert not lens.find_subclasses("pkg.base.Base")
    assert not lens.find_subclasses("extra.Base")
    (tmp_path / "pkg/__init__.py").write_text("from cycle import Base\n")
    (tmp_path / "cycle.py").write_text("from pkg import Base\n")
    assert not Lens(tmp_path).discover_bases("pkg.leaf.Leaf")


def test_nested_class_keeps_module_import_origin(tmp_path):
    (tmp_path / "origin.py").write_text("class T:\n    def check(self): pass\n")
    (tmp_path / "child.py").write_text(
        "from origin import T as Base\nclass Outer:\n    class Inner(Base): pass\n"
    )
    lens = Lens(tmp_path)
    assert lens.lookup_mro_prefix("child.Outer.Inner", "check") == ("origin.T.check",)
    assert lens.find_subclasses("origin.T") == ("child.Outer.Inner",)
