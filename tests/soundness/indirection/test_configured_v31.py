"""Conditional configuration checks on generated source only."""

from collections import Counter
from dataclasses import replace

from tests.soundness.indirection.test_importstring_v31 import make_world
from tests.soundness.indirection.test_native import native, options

from pythonstan.tcb_core.gates import witness_routes_v31 as paths
from pythonstan.tcb_core.gates.indirection_v31.configured_v31 import Scanner
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.options import FixpointPlan

SIMPLE = """import os
from kombu.utils.imports import symbol_by_name as lookup
class First:
    def __init__(self, owner): self.owner=owner
class Last:
    def __init__(self, *,owner): self.owner=owner
class Bad:
    def __init__(self, extra, owner):pass
PLUGINS={'fast':'app:First','slow':'app.Last','wrong':'app.Bad','external':'missing.Hidden'}
def run(item):
    return lookup(os.environ.get('SERVICE'),PLUGINS)(owner=item)
"""
CLASS = """from kombu.utils.imports import symbol_by_name as resolve
class Worker:
    def __init__(self, mode):pass
class Service:
    engine=Worker
    def __init__(self, engine=None):
        self.engine=engine or self.engine
    def make(self):
        return resolve(self.engine)(mode=0)
"""
REGISTRY = (
    SIMPLE.split("def run")[0]
    + """
from functools import cached_property
from importlib.metadata import entry_points
class Configuration:
    def __init__(self):pass
    @property
    def name(self):
        return os.environ.get('SERVICE') or self.offline()
class Source:
    overlays={}
    def __init__(self, app):
        self.app=app

def additions(group):
    available=entry_points(group=group)
    for item in available:
        yield (item.name,item.value)

def configured(name,source):
    name=name or 'fast'
    aliases=dict(PLUGINS,**source.overlays)
    aliases.update(additions('plugins'))
    result=lookup(name,aliases)
    return result

def resolve(name,source):
    if name and '://' in name:
        name=name.split('://',1)[0]
    return configured(name,source),None

def locate(name):
    return lookup(name)

class Host:
    default=None
    source_type='app:Source'
    def __init__(self):
        self._config=Configuration()
    @property
    def config(self):
        if self._config is None:
            self._config=self.fallback()
        return self._config
    @config.setter
    def config(self,replacement):
        self._config=replacement
    @cached_property
    def source(self):
        return locate(self.source_type)(app=self)
    def run(self):
        selected,tag=resolve(self.default or self.config.name,self.source)
        return selected(owner=self)
"""
)


def inspect(source, **kw):
    w = make_world(source, module="app", **kw)
    scanner = Scanner(w)
    rows = scanner.scan()
    for row in rows:
        assert not paths.reason(w, row) and paths.signed_target(row)
        assert row.path[-1].operation == "bind"
        assert len(row.path) <= 64
        assert "existential-arguments" not in row.gaps
        assert all(step.site in w.layout for step in scanner.full[row])
    return w, scanner, rows


def endpoints(source):
    return {r.target for r in inspect(source)[2]}


EXPECTED = {"app.First.__init__", "app.Last.__init__"}


def test_actual_key_and_class_values():
    _, s, rows = inspect(SIMPLE)
    assert {r.target for r in rows} == EXPECTED
    for r in rows:
        assert r.family == "configured.alias" and "external-key-condition" in r.gaps
        assert {"entry-key", "environment-key", "conditional-alias", "loader", "bind"} <= {
            st.operation for st in s.full[r]
        }
    assert endpoints(CLASS) == {"app.Worker.__init__"}


def test_configuration_property_receipts():
    _, s, rows = inspect(REGISTRY)
    assert {r.target for r in rows} == EXPECTED, dict(s.stats)
    for r in rows:
        assert r.caller == "app.Host.run"
        assert {
            "metadata-select",
            "configured-provider",
            "environment-key",
            "overlay-class-default",
            "constructor-bind",
            "registry-update",
            "conditional-alias",
            "stored-instance",
            "unpack-selection",
            "bind",
        } <= {st.operation for st in s.full[r]}
        assert {"external-key-condition", "overlay-default", "registry-key-preserved"} <= set(
            r.gaps
        )


def test_guarded_key_must_preserve_the_selector():
    guarded = REGISTRY.replace("'://' in name", "'fast' in name")
    assert endpoints(guarded) == {"app.Last.__init__"}
    assert not endpoints(REGISTRY.replace("if name and '://' in name", "if name"))


def test_refuse_unbound_selector_mutated_registry_and_unsupported_arguments():
    for text in [
        SIMPLE.replace("os.environ.get('SERVICE')", "item"),
        SIMPLE.replace("os.environ.get('SERVICE')", "item.setting"),
        SIMPLE.replace("os.environ.get('SERVICE')", "os.environ.get(item)"),
        SIMPLE.replace("def run(item)", "def run(item,os)"),
        SIMPLE.replace("def run(item)", "def run(item,PLUGINS)"),
        SIMPLE.replace("def run(item)", "def run(item,lookup)"),
        SIMPLE.replace("def run(item)", "PLUGINS['fast']='app:Bad'\ndef run(item)"),
        SIMPLE.replace("def run(item)", "os.environ['SERVICE']='other'\ndef run(item)"),
        SIMPLE.replace("(owner=item)", "(bad=item)"),
        SIMPLE.replace("(owner=item)", "(*item)"),
        SIMPLE.replace("(owner=item)", "(**item)"),
        SIMPLE.replace("    return lookup", "    if False:return lookup"),
        CLASS.replace("engine=Worker", "engine=Missing"),
        CLASS.replace("def make(self)", "def make(self, *data)").replace("(mode=0)", "(*data)"),
        CLASS + "Service.engine=elsewhere\n",
        CLASS + "Worker.__init__=elsewhere\n",
    ]:
        assert not endpoints(text), text


def test_withdrawn_support_and_unsafe_overlays():
    for text in [
        REGISTRY.replace("@property\n    def config", "@third_party\n    def config"),
        REGISTRY.replace("@config.setter", "@other.setter"),
        REGISTRY.replace("self._config=Configuration()", "self._config=external()"),
        REGISTRY.replace("return os.environ.get('SERVICE')", "return arbitrary()"),
        REGISTRY.replace("overlays={}", "overlays=external()"),
        REGISTRY.replace("overlays={}", "overlays={'fast':'app.Bad'}"),
        REGISTRY.replace("**source.overlays", "**overrides"),
        REGISTRY.replace("self.app=app", "self.overlays=foreign"),
        REGISTRY.replace("available=entry_points(group=group)", "available=get_plugins()"),
        REGISTRY.replace("yield (item.name,item.value)", "yield (item.value,item.name)"),
        REGISTRY.replace("selected,tag=", "tag,selected="),
        REGISTRY.replace("selected,tag=", "selected,tag,third="),
        REGISTRY.replace(
            "return selected(owner=self)", "selected=foreign\n        return selected(owner=self)"
        ),
    ]:
        assert not endpoints(text), text


def test_direction_ids_and_terminal_publication():
    world, _, rows = inspect(SIMPLE)
    ds = [paths.identify(world, "configured", r)[0] for r in rows]
    assert ds and all(paths.Direction.request(d.query()) == d for d in ds)
    other = make_world(SIMPLE, module="app", prefix=True)
    matches = paths._resolve(other, "configured", ds, Counter())
    assert set(matches) == set(ds) and all(matches.values())
    assert not {r.statement for r in rows} & {r.statement for r in matches.values()}
    changed = make_world(SIMPLE.replace("SERVICE", "VARIANT"), module="app")
    assert not paths._resolve(changed, "configured", ds, Counter())
    assert not paths._resolve(other, "configured", [replace(ds[0], proof="0" * 64)], Counter())
    empty = frozenset()
    data = Evidence({}, {}, empty, empty, empty, empty, empty, empty)
    engine = Search(other, data)
    plan = FixpointPlan(
        positive_events=True, conditional_events=True, queries=tuple(d.query() for d in ds)
    )
    paths.release(engine, plan)
    assert len(engine.table.events) == 2
    assert (
        not engine.table.values
        and not engine.table.watch
        and not engine.table.links
        and not engine.table.pending
    )
    assert all(
        not e.exact
        and e.receiver.ident is None
        and e.proof.anchor is None
        and e.proof.allocation is None
        for e in engine.table.events.values()
    )
    site = next(iter(matches.values())).statement
    u, call = other.layout[site]
    for guarded in (
        replace(data, closed=frozenset({site})),
        replace(data, known=frozenset({var(u.scope_id, call.func_var)})),
    ):
        checked = Search(other, guarded)
        paths.release(checked, plan)
        assert not checked.table.events


def test_native_configured_event(tmp_path):
    directions = options(SIMPLE, "configured")
    assert len(directions) == 2
    _, metrics, seen = native(tmp_path, SIMPLE, directions)
    assert metrics["producer_accepted"] == 2 and len(seen) == 2


def test_provider_function_requires_real_module_member_and_call_shape():
    app = """from kombu.utils.imports import symbol_by_name as choose
import os
PROVIDERS={"work":"workers.build"}
def make(item):
    selected=choose(os.environ.get("SERVICE"),PROVIDERS)
    return selected(owner=item)
"""
    modules = {"app": app, "workers": "def build(*, owner): return owner\n"}
    assert endpoints(modules) == {"workers.build"}
    assert not endpoints({"app": app})
    assert not endpoints({**modules, "workers": "def build(owner, missing): return owner\n"})
    assert not inspect(modules, tainted={"workers"})[2]


def test_unconditional_receiver_overwrite_and_replaced_targets():
    assert not endpoints(CLASS.replace("engine or self.engine", "engine"))
    assert not endpoints(CLASS.replace("engine or self.engine", "None"))
    assert not endpoints(CLASS + "setattr(Service,'engine',external)\n")
    assert not endpoints(CLASS + "Worker.__new__=external\n")
    first, _, rows = inspect(CLASS)
    requests = [paths.identify(first, "configured", row)[0] for row in rows]
    changed, _, _ = inspect(CLASS.replace("mode):pass", "mode, *, other):pass"))
    assert requests and not paths._resolve(changed, "configured", requests, Counter())
