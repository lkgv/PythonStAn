"""Dotted imports and C3 dispatch require the actual class behind every binding."""

from __future__ import annotations

import pytest
from tests.soundness.test_convergence_demand_v31 import (
    BASE,
    CALL,
    CALLER,
    HOST,
    SOURCE,
    TARGET,
    assert_event,
    records,
    solve,
)
from tests.soundness.test_verified_dispatch import report

from pythonstan.tcb_core.options import EntryPointDiscoveryMode as Roots

EXPORT = "from .impl import Service as Public\n"
PROVIDER = {"pkg/__init__.py": EXPORT, "pkg/impl.py": BASE}
PUBLIC = "from pkg import Public as Service\n" + HOST
PUBLISHED = "pkg.impl.Service.apply"


@pytest.mark.parametrize(
    "src,files",
    [
        (PUBLIC, PROVIDER),
        ("import pkg as api\n" + HOST.replace("(Service)", "(api.Public)"), PROVIDER),
        ("import pkg.impl as api\n" + HOST.replace("(Service)", "(api.Service)"), PROVIDER),
        ("from pkg import Public\nService = Public\n" + HOST, PROVIDER),
        (
            PUBLIC,
            {**PROVIDER, "pkg/__init__.py": "from .more import Public\n", "pkg/more.py": EXPORT},
        ),
        (PUBLIC, {**PROVIDER, "other.py": BASE}),
    ],
)
def test_only_signed_reexport_or_qualified_parent(tmp_path, src, files):
    out = solve(tmp_path, src, files)
    assert_event(out, src, target=PUBLISHED)
    raw, client, _ = report(out)
    assert not any(c == CALLER and t == "other.Service.apply" for c, t, _ in raw | client)


@pytest.mark.parametrize(
    "provider",
    [
        "",
        "from .missing import Service as Public\n",
        "from . import Public\n",
        "from app import Proxy as Public\n",
        "from .other import Public\n",
        EXPORT + "Public = None\n",
        EXPORT + "del Public\n",
        EXPORT + "from .impl import *\n",
        EXPORT + "def __getattr__(key): return Public\n",
        EXPORT + "def replace():\n    global Public\n    Public = None\n",
        EXPORT + "globals()['Public'] = other\n",
        "if unknown:\n    " + EXPORT,
    ],
)
def test_no_ambiguous_dynamic_or_cyclic_package(tmp_path, provider):
    files = {**PROVIDER, "pkg/__init__.py": provider, "pkg/other.py": "from . import Public\n"}
    assert not records(solve(tmp_path, PUBLIC, files))


@pytest.mark.parametrize(
    "source",
    [
        "super = external\n" + SOURCE,
        "from builtins import super\n" + SOURCE,
        "import builtins\nbuiltins.super = other\n" + SOURCE,
        SOURCE.replace("return super()", "super = replacement\n        return super()"),
        SOURCE.replace("return super()", "__class__ = Service\n        return super()"),
        SOURCE.replace("super()", "other()"),
        SOURCE.replace("super()", "super(Service, self)"),
        SOURCE.replace("super()", "super(Proxy, other)"),
        SOURCE.replace("super()", "super(Proxy)"),
        SOURCE.replace("super()", "super(self, Proxy)"),
        SOURCE.replace("class Proxy", "class Other: pass\nclass Proxy").replace(
            "super()", "super(Other, self)"
        ),
        SOURCE.replace(
            "class Service:", "class Service:\n    def __getattribute__(self,n): return other"
        ),
        SOURCE.replace("class Proxy", "class Other: pass\nclass Proxy").replace(
            "proxy = Proxy()", "Proxy.__bases__=(Other,)\nproxy = Proxy()"
        ),
        SOURCE.replace("class Proxy", "def change(c): return Service\n@change\nclass Proxy"),
        SOURCE.replace("class Proxy", "Service = other\nclass Proxy"),
        SOURCE.replace("    def apply", "    @staticmethod\n    def apply"),
        SOURCE.replace("    def apply", "    @property\n    def apply"),
        SOURCE.replace(CALL, "Service.apply = other\n" + CALL),
        SOURCE.replace(CALL, "del Service.apply\n" + CALL),
        SOURCE.replace(CALL, "setattr(Service, 'apply', replacement)\n" + CALL),
        SOURCE.replace(CALL, "Service.apply.__defaults__ = (1,)\n" + CALL),
        SOURCE.replace("    def relay", "    def __init__(self, needed): pass\n    def relay"),
        SOURCE.replace("    def relay", "    def __new__(cls): return other\n    def relay"),
        SOURCE.replace("    def relay", "    @staticmethod\n    def relay"),
        SOURCE.replace("proxy = Proxy()", "proxy = Proxy(1)"),
        SOURCE.replace(CALL, "def dormant():\n    " + CALL),
        SOURCE.replace(CALL, "def dormant():\n    p=Proxy()\n    p.relay(3, key=False)"),
        SOURCE.replace("proxy = Proxy()", "proxy = unknown"),
        SOURCE.replace("proxy = Proxy()", "proxy = Proxy()\nproxy = other"),
    ],
)
def test_spelling_or_shadow_cannot_prove_a_parent_call(tmp_path, source):
    assert not records(solve(tmp_path, source))


DIAMOND = """class Root:
    def apply(self, x): pass
class Left(Root):
    def relay(self):
        return super().apply(1)
class Right(Root):
    def apply(self, x): pass
class Bottom(Left, Right):
    pass
Bottom().relay()
"""


def test_c3_continues_after_the_lexical_class_in_actual_order(tmp_path):
    out = solve(tmp_path, DIAMOND)
    event = assert_event(out, DIAMOND, target="app.Right.apply", caller="app.Left.relay")
    assert event.receiver.cls == "app.Bottom"
    raw, client, _ = report(out)
    assert ("app.Left.relay", "app.Root.apply", 5) not in raw | client


def test_unresolved_or_blocking_diamond_member(tmp_path):
    code = DIAMOND.replace(
        "class Right(Root):\n    def apply(self, x): pass", "class Right(Root):\n    apply = other"
    )
    assert not records(solve(tmp_path, code))


def test_earlier_class_body_alias_uses_real_function_identity(tmp_path):
    text = SOURCE.replace("class Proxy", "    action = apply\nclass Proxy").replace(
        ".apply(", ".action("
    )
    assert_event(solve(tmp_path, text), text, marker=".action(")
    changed = text.replace("    action = apply", "    action = apply\n    action = other")
    assert not records(solve(tmp_path, changed))


def test_qualified_base_gets_an_explicit_receiver(tmp_path):
    source = SOURCE.replace("super().apply(*", "Service.apply(self, *")
    assert_event(solve(tmp_path, source), source, kind="qualified")
    bad = source.replace("Service.apply(self, *", "Service.apply(other, *")
    assert not records(solve(tmp_path, bad))


@pytest.mark.parametrize("holder", ["", "live = "])
def test_real_initializer_entry_with_or_without_result_slot(tmp_path, holder):
    source = SOURCE.replace("return super()", "super()")
    source = source.replace("def relay(", "def __init__(").replace(
        "proxy = Proxy()\n" + CALL, holder + "Proxy(3, key=True)"
    )
    assert_event(solve(tmp_path, source), source, caller="app.Proxy.__init__")


def test_wrong_entry_does_not_supply_a_formal(tmp_path):
    src = SOURCE.replace("relay(self, *", "relay(self, required, *").replace(CALL, "proxy.relay()")
    assert not records(solve(tmp_path, src))


def test_bound_receiver_does_not_come_from_the_proposed_owner(tmp_path):
    code = SOURCE.replace("super()", "self").replace(
        "class Proxy", "class Decoy: pass\nclass Proxy"
    )
    assert_event(solve(tmp_path, code), code, target=TARGET, kind="packed")
    assert not records(solve(tmp_path, code.replace("proxy = Proxy()", "proxy = Decoy()")))


@pytest.mark.parametrize(
    "source,files",
    [
        ("import pkg.impl\n" + HOST.replace("(Service)", "(pkg.impl.Service)"), PROVIDER),
        (PUBLIC, {**PROVIDER, "pkg/__init__.py": "from .impl import Service\nPublic = Service\n"}),
    ],
)
def test_ambiguous_namespace_or_open_import_stays_open(tmp_path, source, files):
    # A dotted import may have two module atoms at its head. The assignment
    # re-export has a live defining slot but an open importing slot.
    out = solve(tmp_path, source, files)
    s = out.pt_solver
    label = "pkg" if source.startswith("import") else "Service"
    module = next(u for u in s._scopes.values() if u.qualname == "app")
    from pythonstan.tcb_core.lattice import intern_table as ids

    key = s._intern._slot_map[ids.make_var_slot_desc(module.scope_id, label)]
    val = s.get_slot_val(key)
    assert len(val.v_exact) != 1 or val.omega_open
    assert not records(out)


@pytest.mark.parametrize(
    "lead,parent",
    [
        ("import pkg as api\n", "api.Public"),
        ("import pkg.impl as api\n", "api.Service"),
        ("from pkg import impl as api\n", "api.Service"),
    ],
)
def test_explicit_super_qualified_start_needs_real_parent_and_same_receiver(tmp_path, lead, parent):
    provider = BASE.replace("class Service", "class Root") + "class Service(Root): pass\n"
    files = {**PROVIDER, "pkg/impl.py": provider}
    src = lead + HOST.replace("(Service)", f"({parent})").replace(
        "super()", f"super({parent}, self)"
    )
    assert_event(solve(tmp_path, src, files), src, target="pkg.impl.Root.apply")
    changed = src.replace("return super(", "api = other\n        return super(")
    assert not records(solve(tmp_path, changed, files))


@pytest.mark.parametrize(
    "lead,parent",
    [
        ("import pkg as api\n", "api.Public"),
        ("import pkg.impl as api\n", "api.Service"),
    ],
)
def test_qualified_parent_without_unpack_uses_its_actual_class_slot(tmp_path, lead, parent):
    src = lead + HOST.replace("(Service)", f"({parent})").replace(
        "super().apply(*args, **kwargs)", f"{parent}.apply(self, 3, key=False)"
    )
    assert_event(solve(tmp_path, src, PROVIDER), src, target=PUBLISHED, kind="qualified")
    changed = src.replace(".apply(self, 3", ".apply(foreign, 3")
    assert not records(solve(tmp_path, changed, PROVIDER))


def test_method_replacement_requires_closed_disjoint_receivers(tmp_path):
    extra = """class Helper:
    def __init__(self):
        self.apply = 0
Helper()
"""
    clean = SOURCE + extra
    # A library placeholder can have other real receivers. Disjointness
    # requires every competitor to have a closed, independently checked row.
    assert not records(solve(tmp_path, clean))
    roots = Roots.MODULE_TOP_ONLY
    assert_event(solve(tmp_path, clean, roots=roots), clean)
    joined = clean + "class Shared(Proxy, Helper): pass\n"
    assert not records(solve(tmp_path, joined, roots=roots))
    assert not records(solve(tmp_path, clean + "Helper.__init__(proxy)\n", roots=roots))
