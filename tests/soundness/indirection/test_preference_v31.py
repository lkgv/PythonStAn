"""Signed startup registration, singleton fallback and portable dotted import proof."""

from collections import Counter

from pythonstan.tcb_core.gates import witness_routes_v31 as paths
from pythonstan.tcb_core.gates.indirection_v31.preference_v31 import Scanner
from tests.soundness.indirection.test_importstring_v31 import make_world

MODULES = {
    "settings": """registry={}
def install(name=None, default=None):
    registry[name]={'default':default}
class Preferences:
    def __getattr__(self, name):
        return registry[name]['default']
options=Preferences()
""",
    "bootstrap": """from settings import install
install(name='TASK',default='jobs.execute')
""",
    "helpers": """from importlib import import_module as resolve
def locate(text):
    try:
        where, what=text.rsplit('.',1)
        provider=resolve(where)
        return getattr(provider,what)
    except ImportError:
        raise LookupError(text)
""",
    "jobs": "def execute(value):return value\n",
    "driver": """from helpers import locate
from settings import options as selected
def run(value):
    name=selected.TASK
    target=locate(name)
    return target(value)
""",
}


def inspect(modules):
    world = make_world(modules)
    s = Scanner(world)
    rows = s.scan()
    for row in rows:
        assert not paths.reason(world, row)
        assert paths.signed_target(row) and row.path[-1].operation == "bind"
        assert row.family == "preference.default" and len(row.path) <= 64
        assert {
            "setting-registration",
            "store-setting",
            "access-default",
            "path-partition",
            "path-import",
            "path-member",
            "path-return",
            "resolve-string",
            "bind",
        } <= set(s.operation for s in s.full[row])
    return world, s, rows


def changed(key, old, new):
    assert old in MODULES[key]
    return {**MODULES, key: MODULES[key].replace(old, new)}


def test_physical_registered_default():
    world, s, rows = inspect(MODULES)
    assert [(row.caller, row.target) for row in rows] == [("driver.run", "jobs.execute")], dict(
        s.stats
    )
    address, _ = paths.identify(world, "preference", rows[0])
    shifted = make_world(MODULES, prefix=True)
    current = paths._resolve(shifted, "preference", [address], Counter())
    assert current[address].statement != rows[0].statement
    rebound = make_world(changed("bootstrap", "jobs.execute", "foreign.execute"))
    assert not paths._resolve(rebound, "preference", [address], Counter())


def test_loader_constructor_shape_and_list_element():
    modules = changed("bootstrap", "'jobs.execute'", "['jobs.Session']")
    modules["driver"] = """from settings import options
from helpers import locate
def run(value):
    for label in options.TASK:
        handler=locate(label)
        return handler(value)
"""
    modules["jobs"] = "class Session:\n    def __init__(self,value): self.value=value\n"
    _, s, rows = inspect(modules)
    assert [r.target for r in rows] == ["jobs.Session.__init__"], dict(s.stats)
    assert "setting-element" in {step.operation for step in s.full[rows[0]]}
    modules["jobs"] = "class Session:\n    def __init__(self,value,other): pass\n"
    assert not inspect(modules)[2]


def test_foreign_registries_and_impossible_defaults():
    for key, old, new in [
        ("settings", "registry[name]", "registry['other']"),
        ("settings", "{'default':default}", "{'default':name}"),
        ("settings", "return registry[name]['default']", "return registry[name]['override']"),
        ("settings", "return registry[name]['default']", "return external()"),
        ("settings", "options=Preferences()", "options=provider()"),
        ("settings", "class Preferences:", "class Preferences:\n    TASK=external"),
        ("settings", "options=Preferences()", "options=Preferences()\noptions.TASK=external"),
        ("bootstrap", "TASK", "OTHER"),
        ("bootstrap", "jobs.execute", "jobs:execute"),
        ("bootstrap", "default='jobs.execute'", "default=foreign()"),
        ("bootstrap", "install(name", "if false_guard: install(name"),
        ("bootstrap", "from settings import install", "from foreign import install"),
        ("driver", "target(value)", "target()"),
        ("driver", "target(value)", "target(*value)"),
        ("driver", "target(value)", "target(**value)"),
        ("driver", "name=selected.TASK", "name=value.TASK"),
        ("driver", "target=locate(name)", "target=locate(value)"),
        ("driver", "return target(value)", "target=foreign\n    return target(value)"),
    ]:
        assert not inspect(changed(key, old, new))[2], (key, old, new)
    assert not inspect({**MODULES, "extra": MODULES["bootstrap"]})[2]


def test_resolver_identity_and_unpacking():
    for old, new in [
        ("rsplit", "split"),
        ("rsplit('.',1)", "rsplit(':',1)"),
        ("rsplit('.',1)", "rsplit('.',2)"),
        ("where, what", "what, where"),
        ("provider=resolve(where)", "provider=resolve(what)"),
        ("from importlib", "from foreign"),
        ("getattr(provider,what)", "getattr(provider,where)"),
        ("getattr(provider,what)", "getattr(provider,what,foreign)"),
        ("getattr(provider,what)", "external(provider,what)"),
        ("def locate(text):", "def locate(text):\n    getattr=external"),
        ("def locate(text):", "def locate(text,other):"),
    ]:
        assert not inspect(changed("helpers", old, new))[2], (old, new)


def test_competing_registration_and_statically_false_prefix():
    assert not inspect({**MODULES, "settings": MODULES["settings"] + "registry.clear()\n"})[2]
    assert not inspect({**MODULES, "other": "import jobs\njobs.execute=foreign\n"})[2]
    assert not inspect(
        changed("settings", "    registry[name]=", "    if name: return\n    registry[name]=")
    )[2]
    normal = changed(
        "settings",
        "    registry[name]=",
        "    if name is None: raise ValueError\n    registry[name]=",
    )
    _, s, rows = inspect(normal)
    assert len(rows) == 1, dict(s.stats)


FALLBACK = """from django.conf import settings as external
registry={}
def install(name=None, default=None, temporary=False):
    if name is None: raise ValueError
    if hasattr(external, name): temporary=False
    registry[name]={'default':default,'temporary':temporary}
class Preferences:
    def __getattr__(self, name):
        try:
            item=registry[name]
        except KeyError:
            return getattr(external,name)
        if item['temporary']:
            return self.cached(name)
        return getattr(external,name,item['default'])
options=Preferences()
"""


def test_imported_settings_fallback_and_flag():
    modules = {**MODULES, "settings": FALLBACK}
    _, s, rows = inspect(modules)
    assert [r.target for r in rows] == ["jobs.execute"], dict(s.stats)
    assert "override-absent" in rows[0].gaps and any(
        st.operation == "settings-branch" for st in s.full[rows[0]]
    )
    for old, new in [
        ("temporary=False):", "temporary=True):"),
        ("temporary=False\n", "temporary=True\n"),
        ("item['default']", "item['foreign']"),
        ("getattr(external,name,item", "getattr(external,other,item"),
        ("from django.conf", "from untrusted"),
        ("item=registry[name]", "item=another[name]"),
    ]:
        assert not inspect({**modules, "settings": FALLBACK.replace(old, new)})[2]


def test_cross_module_replacement_and_external_override():
    other = "from settings import registry as table\ntable['TASK']={'default':'missing.handler'}\n"
    assert not inspect({**MODULES, "replacing": other})[2]
    assert not inspect({**MODULES, "settings": FALLBACK + "external.TASK='foreign.handler'\n"})[2]


def test_native_registered_call_is_terminal(tmp_path):
    from tests.soundness.indirection.test_native import native, options

    source = (
        MODULES["settings"]
        + MODULES["helpers"]
        + MODULES["jobs"]
        + """
install(name='TASK',default='app.execute')
def run(value):
    from app import options as chosen
    return locate(chosen.TASK)(value)
"""
    )
    ds = options(source, "preference")
    assert len(ds) == 1
    _, metrics, seen = native(tmp_path, source, ds)
    assert metrics["producer_accepted"] == 1 and len(seen) == 1
