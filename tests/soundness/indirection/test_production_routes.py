"""Production directions retain one address in both Library and Full worlds."""

from collections import Counter

from tests.soundness.indirection.deferred_examples import BASE, USERS
from tests.soundness.indirection.fixture import world
from tests.soundness.indirection.test_native import native, options

from pythonstan.tcb_core.gates import witness_routes_v31 as paths


def example():
    return {"tests/__init__.py": "", "tests/test_build.py": "from app import Alpha, Beta\n" + USERS}


def test_template_survives_unrelated_test_only_activations():
    directions = options(BASE, "delayed")
    full = world(BASE, example())
    count = Counter()
    view = paths.production_view(full, count)
    assert count["producer_filtered_modules"] == 2
    assert view.tainted is full.tainted
    assert view.lens.modules["app"] is full.lens.modules["app"]
    assert all(full.units[i] is v for i, v in view.units.items())
    assert not any(u.module_qualname.startswith("tests") for u in view.units.values())
    reached = paths._resolve(full, "delayed", directions, count, view=view)
    assert directions and set(reached) == set(directions) and None not in reached.values()


def test_changed_production_bind_does_not_reuse_an_external_template():
    directions = options(BASE, "delayed")
    full = world(BASE.replace("self.cls=target", "self.cls=None"), example())
    assert not paths._resolve(full, "delayed", directions, Counter())


def test_production_only_inputs_do_not_rebuild():
    w = world(BASE)
    assert paths.production_view(w, Counter()) is w


def test_original_full_world_retains_refusal():
    directions = options(BASE, "delayed")
    full = world(BASE, example())
    full.tainted = frozenset({"app"})
    assert not paths._resolve(full, "delayed", directions, Counter())


def test_full_world_keeps_test_slots_and_calls_unchanged(tmp_path):
    for name, text in example().items():
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
    choices = options(BASE, "delayed")
    control, _, _ = native(tmp_path, BASE, [])
    actual, counts, seen = native(tmp_path, BASE, choices)
    assert not counts["producer_reason_unavailable"]
    assert counts["producer_filtered_modules"] == 2
    assert actual._call_evidence == control._call_evidence
    assert actual._vals == control._vals
    assert actual._frames.stats() == control._frames.stats()
    assert all(h.startswith("app.") and t.startswith("app.") for h, t in seen)
