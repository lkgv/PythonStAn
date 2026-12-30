"""The stdlib name recognizer must terminate on cyclic, flow-insensitive load maps."""

from types import SimpleNamespace
from typing import cast

from scripts.v31.replay_hooks import verify

from pythonstan.tcb_core.global_base.async_stdlib_hooks import HookIndex, resolve_hook_tag
from pythonstan.tcb_core.ir_nodes import IRScopeUnit


def resolve(name, loads, aliases=None, *, imports=None, definitions=None, modules=()):
    unit = cast(IRScopeUnit, SimpleNamespace(scope_id=1, module_qualname="pkg"))
    module = cast(IRScopeUnit, SimpleNamespace(scope_id=0))
    idx = cast(
        HookIndex,
        SimpleNamespace(
            imports=imports or {},
            defs=definitions or {},
            modules={"pkg": module, **dict.fromkeys(modules)},
        ),
    )
    return resolve_hook_tag(unit, name, aliases or {}, loads, idx)


def test_direct_self_reference_and_prefix_leading_into_cycle():
    self_loop = {"f": ("f", "item")}
    assert resolve("f", self_loop) is None
    assert resolve("run", {"run": ("f", "g"), **self_loop}) is None
    assert resolve("f", {"f": ("v", "step"), "v": ("f", "owner")}) is None


def test_alias_is_resolved_at_each_load_before_cycle_detection():
    loads = {"a": ("x", "next"), "b": ("y", "next")}
    assert resolve("a", loads, {"x": "b", "y": "a"}) is None
    assert (
        resolve("a", loads, {"x": "b", "y": "a"}, imports={(1, "b"): "pkg"}) == "project:pkg.next"
    )


def test_module_and_lexical_resolution_and_marker_propagation():
    loads = {"r": ("sub", "leaf"), "sub": ("p", "child")}
    assert resolve("r", loads, imports={(0, "p"): "pkg"}) == "pkg.child.leaf"
    assert (
        resolve("r", loads, imports={(0, "p"): "pkg"}, modules=("pkg.child",))
        == "project:pkg.child.leaf"
    )
    assert resolve("r", loads, imports={(0, "p"): "pkg", (1, "p"): "ext"}) == "ext.child.leaf"
    definitions = {(0, "p"): SimpleNamespace(qualname="pkg.Outer")}
    assert resolve("p", {}, definitions=definitions) == "project:pkg.Outer"
    assert resolve("sub", loads, definitions=definitions) == "pkg.Outer.child"
    assert resolve("r", loads) is None


def test_long_finite_chain_preserves_attribute_order_without_python_recursion():
    loads = {str(i + 1): (str(i), f"a{i}") for i in range(2000)}
    result = resolve("2000", loads, imports={(1, "0"): "functools"})
    assert result == "functools." + ".".join(f"a{i}" for i in range(2000))


def test_self_rebinding_call_does_not_break_native_analysis(tmp_path):
    verify(tmp_path)
