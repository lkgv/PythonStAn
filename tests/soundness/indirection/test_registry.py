"""Direct synthetic source-only regressions independent of observed outcomes."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from pythonstan.tcb_core.gates.indirection_v31.p03_support import _span, ir
from pythonstan.tcb_core.gates.indirection_v31.registry_table import Proposal, Step, scan

from .fixture import EXAMPLE, world
from .verify_paths import verify_rows

CLASSES = """class A:
    def __init__(self, x): self.x = x
    def run(self): return self.x

class B:
    def __init__(self, y): self.y = y
    def run(self): return self.y
"""
TABLE = "TABLE = {'a': A, 'b': B}\n"
LOCAL = "def use(): return TABLE['a'](1).run()\n"
DYNAMIC = "def use(key): return TABLE[key](1).run()\n"
MODULE = CLASSES + TABLE + LOCAL
A = {"app.A", "app.A.__init__", "app.A.run"}
B = {i.replace("app.A", "app.B") for i in A}


def source(src=MODULE, others=None, host="app.use"):
    w = world(src, others)
    rows = list(scan(w))
    verify_rows(w, rows)
    assert len(rows) == len({(x.caller, x.target, x.span, x.statement) for x in rows})
    for row in rows:
        assert isinstance(row, Proposal)
        u, st = w.layout[row.statement]
        assert u.qualname == row.caller and row.span == _span(st)
        assert isinstance(st, ir.IRCallStmt) and row.statement not in u.compiler_only_dispatch_ids
        assert row.target in w.keys and len(w.keys[row.target]) == 1
        assert row.level in ("fixed-source", "positive-only", "conditional")
        assert len(row.path) > 1 and row.path[-1].site == st.stmt_id
        assert all(isinstance(step, Step) and step.site in w.layout for step in row.path)
        assert any(
            step.operation in ("lookup", "getattr-symbol", "symbol", "module-attribute")
            for step in row.path
        )
    return [x for x in rows if x.caller == host]


def targets(rows):
    return {x.target for x in rows}


def test_literal_has_source_audit_and_no_runtime_claim():
    rows = source()
    assert targets(rows) == A
    assert all(row.level == "positive-only" and "mutable-mapping" in row.gaps for row in rows)
    assert all("source-readonly" in {p.operation for p in r.path} for r in rows)
    with pytest.raises(FrozenInstanceError):
        rows[0].target = "other"
    assert source() == rows


def test_dynamic_key_is_always_conditional_and_preserves_each_target():
    rows = source(CLASSES + TABLE + DYNAMIC)
    assert targets(rows) == A | B
    assert all("lookup-key" in x.gaps and x.level == "conditional" for x in rows)


@pytest.mark.parametrize(
    "code",
    [
        "TABLE={'a':A}\nTABLE['b']=B\n",
        "TABLE=dict(a=A, b=B)\n",
        "BASE={'a':A, 'b':B}\nTABLE=dict(BASE)\n",
        "BASE={'a':A, 'b':B}\nTABLE=BASE.copy()\n",
        "TABLE={}\nTABLE.update({'a':A, 'b':B})\n",
        "TABLE={}\nTABLE.setdefault('a',A)\n",
        "TABLE={'a':B, 'a':A}\n",
    ],
)
def test_table_creation_and_writes(code):
    rows = source(CLASSES + code + LOCAL)
    assert targets(rows) == A
    assert not any(x.level == "fixed-source" for x in rows)


def test_mapping_proxy_uses_only_a_fresh_inline_backing():
    header = "from types import MappingProxyType as freeze\n"
    rows = source(header + CLASSES + "TABLE=freeze({'a':A})\n" + LOCAL)
    assert targets(rows) == A
    assert all("read-only-proxy" in {p.operation for p in x.path} for x in rows)
    assert not source(header + CLASSES + "raw={'a':A}\nTABLE=freeze(raw)\n" + LOCAL)


def test_alias_halts_the_source_readonly_check():
    rows = source(CLASSES + TABLE + "alias=TABLE\n" + LOCAL)
    assert targets(rows) == A
    assert all("source-readonly" not in {p.operation for p in x.path} for x in rows)


def test_class_level_table_and_get():
    src = (
        CLASSES
        + """class Namespace:
    table={'a':A, 'b':B}
    def use(self): return self.table.get('a')(1).run()
"""
    )
    rows = source(src, host="app.Namespace.use")
    assert targets(rows) == A
    assert all("class-state" in x.gaps for x in rows)


def test_table_instance_values_and_factory_return():
    src = (
        CLASSES
        + """def library():
    result={'a':A(1)}
    result.update({'b':B(2)})
    return result
class Dispatch:
    def __init__(self):
        self.entries=library()
    def find(self,key):
        return self.entries[key]
    def use(self,key):
        obj=self.find(key)
        return obj.run()
"""
    )
    rows = source(src, host="app.Dispatch.use")
    assert targets(rows) == {"app.A.run", "app.B.run"}
    assert all("field-origin" in x.gaps for x in rows)


def test_explicit_registration_and_distinct_allocations():
    src = (
        CLASSES
        + """class Registry(dict):
    def add(self, name, impl):
        self[name]=impl
TABLE=Registry()
OTHER=Registry()
TABLE.add('a',A)
OTHER.add('a',B)
"""
        + LOCAL
    )
    rows = source(src)
    assert targets(rows) == A
    assert all("register" in {p.operation for p in r.path} for r in rows)


def test_plain_registration_function():
    src = (
        CLASSES
        + """TABLE={}
def install(key, target): TABLE[key]=target
install('a', A)
install('b', B)
"""
        + LOCAL
    )
    assert targets(source(src)) == A
    assert not source(src.replace("install('a', A)", "install('a')"))


def test_direct_decorator():
    src = """TABLE={}
def register(f):
    TABLE[f.__name__]=f
    return f
@register
def handler(x): return x
def use(): return TABLE['handler'](1)
"""
    rows = source(src)
    assert targets(rows) == {"app.handler"}
    assert rows[0].family == "P03.registered"


def test_parameterized_decorator_does_not_splice_two_activations():
    src = """TABLE={}
def register(name):
    def inner(fn):
        TABLE[name]=fn
        return fn
    return inner
@register('a')
def first(x): return x
@register('b')
def second(x): return x
def use(): return TABLE['b'](1)
"""
    assert targets(source(src)) == {"app.second"}


def test_classmethod_registrar_with_closure():
    src = """class Catalog:
    entries={}
    @classmethod
    def add(cls,key):
        def register(fn):
            cls.entries[key]=fn
            return fn
        return register
@Catalog.add('run')
def action(value): return value
def use(): return Catalog.entries['run'](5)
"""
    assert targets(source(src)) == {"app.action"}


def test_class_registered_by_decorator():
    rows = source(EXAMPLE, host="app.run")
    assert "app.B" in targets(rows)
    item = next(r for r in rows if r.target == "app.B")
    assert {"decorator-registration", "register", "lookup"} <= {p.operation for p in item.path}


def test_imported_literal_and_package_alias():
    src = """from importlib import import_module as load
def use():
    cls=getattr(load('pkg'),'Public')
    return cls(3).run()
"""
    files = {
        "pkg/__init__.py": "from .impl import A as Public\n",
        "pkg/impl.py": CLASSES,
    }
    rows = source(src, files)
    assert targets(rows) == {q.replace("app.", "pkg.impl.") for q in A}
    assert all(x.family == "P03.getattr" for x in rows)


@pytest.mark.parametrize("spelling", ["app:A", "app.A"])
def test_external_loader_has_an_explicit_gap(spelling):
    src = (
        "from external import symbol_by_name as load\n"
        + CLASSES
        + f"def use(): return load({spelling!r})(3).run()\n"
    )
    rows = source(src)
    assert targets(rows) == A and all("external-loader" in r.gaps for r in rows)


def test_alias_to_symbol():
    src = (
        "from external import symbol_by_name\n"
        + CLASSES
        + """names={'one':'app:A','two':'app:B'}
def use():return symbol_by_name('two', aliases=names)(2).run()
"""
    )
    rows = source(src)
    assert targets(rows) == B and all(x.family == "P03.alias-import" for x in rows)


def test_module_string_split_preserves_pairing():
    src = """from importlib import import_module
MAP={'a':'left:A','b':'right:B'}
def use(key):
    mod, sep, name=MAP[key].partition(':')
    candidate=getattr(import_module(mod),name)
    return candidate(1)
"""
    rows = source(src, {"left.py": CLASSES, "right.py": CLASSES})
    assert targets(rows) == {"left.A", "left.A.__init__", "right.B", "right.B.__init__"}


def test_forwarded_factory_binds_one_key():
    src = (
        CLASSES
        + TABLE
        + """def factory(key): return TABLE[key]
def use():
    selected=factory('b')
    return selected(5).run()
"""
    )
    assert targets(source(src)) == B


@pytest.mark.parametrize(
    "bad",
    [
        "def use(): return TABLE['a']()\n",
        "def use(): return TABLE['missing'](1)\n",
        "def use(): return TABLE['a'](1,2)\n",
        "def use(): return TABLE['a'](1,x=2)\n",
        "def use(): return TABLE['a'](1).run(2)\n",
        "def use(TABLE): return TABLE['a'](1)\n",
        "def use(): return A(1).run()\n",
        "def use(): return TABLE['a'](1)()\n",
    ],
)
def test_no_invalid_call_or_unrelated_alias(bad):
    rows = source(CLASSES + TABLE + bad)
    if ".run(2)" in bad or "(1)()" in bad:
        assert targets(rows) == A - {"app.A.run"}
    else:
        assert not rows


@pytest.mark.parametrize(
    "prefix",
    [
        "TABLE = other\n",
        "del TABLE\n",
        "def change():\n    global TABLE\n    TABLE={}\n",
    ],
)
def test_ambiguous_table_name_declines(prefix):
    assert not source(CLASSES + TABLE + prefix + LOCAL)


def test_symbol_name_alone_does_not_find_an_unrelated_module():
    src = """from external import symbol_by_name as lookup
def use(): return lookup('missing:A')(1)
"""
    assert not source(src, {"other.py": CLASSES})


def test_shadowed_getattr_and_import_are_not_builtins():
    src = (
        "from importlib import import_module\n"
        + CLASSES
        + "def use(getattr): return getattr(import_module('app'),'A')(1)\n"
    )
    assert not source(src)
    assert not source(src.replace("use(getattr)", "use(import_module)"))


def test_no_arbitrary_instance_or_decorator_callback():
    src = """class Callback:
    def __call__(self, x): pass
def register(f): return f
@register
def ordinary(x): return x
T={'x':Callback()}
def use():
    ordinary(1)
    T['x'](3)
"""
    assert not source(src)


def test_open_signature_is_reported_as_a_gap():
    src = CLASSES + TABLE + "def use(*args): return TABLE['a'](*args)\n"
    rows = source(src)
    assert targets(rows) == A - {"app.A.run"}
    assert all(any(g.startswith("open-") for g in x.gaps) for x in rows)


def test_guarded_classes_need_signed_unique_origins():
    src = (
        CLASSES
        + """def catalog():
    out={'a':A}
    if enabled:
        out.update({'b':Child})
    return out
if enabled:
    class Child(B): pass
def use():return catalog()['b'](1).run()
"""
    )
    rows = source(src)
    assert targets(rows) == {"app.Child", "app.B.__init__", "app.B.run"}
    assert all("conditional-class" in r.gaps for r in rows)
    duplicate = src.replace("def use()", "else:\n    class Child(A): pass\ndef use()")
    assert not source(duplicate)


def test_unknown_branch_default_stays_open():
    src = (
        CLASSES
        + TABLE
        + """def use(key):
    if key is None:
        key='a'
    return TABLE[key](1)
"""
    )
    rows = source(src)
    assert targets(rows) == (A | B) - {"app.A.run", "app.B.run"}
    assert all("lookup-key" in r.gaps for r in rows)


@pytest.mark.parametrize(
    "mutation",
    ["TABLE.clear()", "TABLE.pop('a')", "del TABLE['a']", "TABLE.__delitem__('a')"],
)
def test_destructive_update_cannot_be_a_stable_table(mutation):
    rows = source(CLASSES + TABLE + mutation + "\n" + LOCAL)
    assert all("destructive-update" in x.gaps and x.level == "conditional" for x in rows)
    assert not any(s.operation == "source-readonly" for r in rows for s in r.path)


def test_separate_allocation_activations_in_a_function():
    src = (
        CLASSES
        + """def create(handler):
    d={}
    d['a']=handler
    return d
TABLE=create(A)
OTHER=create(B)
"""
        + LOCAL
    )
    assert targets(source(src)) == A


def test_separate_allocation_activations_in_a_holder():
    src = (
        CLASSES
        + """class Pool:
    def __init__(self): self.entries={}
    def add(self,key,handler): self.entries[key]=handler
first=Pool()
second=Pool()
first.add('a',A)
second.add('a',B)
def use():return first.entries['a'](1).run()
"""
    )
    rows = source(src)
    assert targets(rows) == A


def test_decorator_delegates_to_a_existing_registrar():
    src = (
        CLASSES
        + """class Catalog(dict):
    def add(self, key, fn): self[key]=fn
TABLE=Catalog()
def register(key):
    def attach(fn):
        TABLE.add(key,fn)
        return fn
    return attach
@register('a')
def action(value):return value
@register('b')
def other(value):return value
def use():return TABLE['a'](1)
"""
    )
    rows = source(src)
    assert targets(rows) == {"app.action"}
    assert any(s.operation == "registration-forward" for r in rows for s in r.path)


def test_dynamic_import_marker_and_external_module_mutation():
    src = """from importlib import import_module
def use():return import_module('app').A(3).run()
"""
    rows = source(CLASSES + src)
    assert targets(rows) == A
    guarded = source(CLASSES + src + "def change(module): module.A=B\n")
    assert targets(guarded) == A and all("module-interference" in x.gaps for x in guarded)


@pytest.mark.parametrize(
    "bad",
    [
        "def use(*args): return TABLE['a'](*args,2,3)",
        "def use(*args): return TABLE['a'](*args,invalid=3)",
        "def use(**kw): return TABLE['a'](1,x=3,**kw)",
        "def use(**kw): return TABLE['a'](1,2,**kw)",
    ],
)
def test_open_shape_cannot_remove_explicit_contradiction(bad):
    assert not source(CLASSES + TABLE + bad + "\n")


def test_initialized_holder_forwarded_to_actual_parameter():
    src = (
        CLASSES
        + """class Context:
    def __init__(self):
        self.types={'a':A}
    def start(self): return through(self)
def through(arg):return use(arg)
def use(env):return env.types['a'](1).run()
"""
    )
    rows = source(src)
    assert targets(rows) == A
    assert all("caller-reachability" in r.gaps for r in rows)
    assert all(sum(s.operation == "incoming" for s in r.path) >= 2 for r in rows)
    assert not source(src.replace("through(self)", "through(unknown)"))


def test_unconnected_field_spelling_cannot_suggest_a_registry():
    src = (
        CLASSES
        + """class Context:
    def __init__(self): self.registry={'a':A}
def use(env):return env.registry['a'](1).run()
"""
    )
    assert not source(src)


def test_unresolved_key_allows_get_default_as_conditional():
    src = (
        CLASSES
        + """T={'a':A}
def use(key): return T.get(key,B)(3).run()
"""
    )
    rows = source(src)
    assert targets(rows) == A | B
    assert all("mapping-fallback" in r.gaps for r in rows if r.target in B)


def test_module_split_does_not_splice_two_literal_invocations():
    src = """from importlib import import_module
def use(mod,name): return getattr(import_module(mod),name)(1)
def setup():
    use('left','A')
    use('right','B')
"""
    rows = source(src, {"left.py": CLASSES, "right.py": CLASSES})
    assert targets(rows) == {"left.A", "left.A.__init__", "right.B", "right.B.__init__"}


def test_literal_ids_do_not_collapse_distinct_punctuation():
    src = """from importlib import import_module
TABLE={'a-b':('left','A'),'c-d':('right','B')}
def use(key):
    pair=TABLE[key]
    return getattr(import_module(pair[0]),pair[1])(1)
"""
    rows = source(src, {"left.py": CLASSES, "right.py": CLASSES})
    assert targets(rows) == {"left.A", "left.A.__init__", "right.B", "right.B.__init__"}


def test_two_supplied_keys_carry_separate_incoming_receipts():
    src = (
        CLASSES
        + TABLE
        + """def use(key): return TABLE[key](1)
def setup():
    use('a')
    use('b')
"""
    )
    rows = source(src)
    assert targets(rows) == (A | B) - {"app.A.run", "app.B.run"}
    by_class = {r.target: [s.site for s in r.path if s.operation == "incoming"] for r in rows}
    assert all(len(calls) == 1 for calls in by_class.values())
    assert by_class["app.A"] != by_class["app.B"]


def test_distinct_holder_and_key_calls_cannot_cross():
    src = (
        CLASSES
        + """class C:
    def __init__(self):self.types={'a':A,'b':Bad}
    def apply(self):return use(self,'a')
class D:
    def __init__(self):self.types={'a':Bad,'b':B}
    def apply(self):return use(self,'b')
class Bad(A):pass
def use(holder,key):return holder.types[key](1)
"""
    )
    rows = source(src)
    assert targets(rows) == (A | B) - {"app.A.run", "app.B.run"}
    for r in rows:
        assert len({s.site for s in r.path if s.operation == "incoming"}) == 1


def test_fresh_literal_keyword_pack_and_mutated_named_mapping():
    rows = source(CLASSES + TABLE + "def use(): return TABLE['a'](**{'x':1})\n")
    assert targets(rows) == A - {"app.A.run"}
    assert not any(g.startswith("open-") for r in rows for g in r.gaps)
    src = (
        CLASSES
        + TABLE
        + """kw={'x':1}
def update():
    kw.clear()
update()
def use():return TABLE['a'](**kw)
"""
    )
    assert all(any(g.startswith("open-") for g in r.gaps) for r in source(src))


@pytest.mark.parametrize("params", ["**{1:2}", "**42", "*None"])
def test_definitely_invalid_spreads(params):
    assert not source(CLASSES + TABLE + f"def use(): return TABLE['a']({params})\n")


def test_proxy_does_not_hide_descriptor_interference():
    header = "from types import MappingProxyType\n"
    src = header + CLASSES + "TABLE=MappingProxyType({'a':A})\nA.run=B.run\n" + LOCAL
    methods = [x for x in source(src) if x.target.endswith(".run")]
    assert all("member-interference" in x.gaps and x.level == "conditional" for x in methods)


def test_custom_mapping_hooks_are_explicit():
    src = (
        CLASSES
        + """class Catalog(dict):
    def __getitem__(self,key): return B
    def __setitem__(self,key,f): pass
TABLE=Catalog()
TABLE['a']=A
"""
        + LOCAL
    )
    rows = source(src)
    assert rows and all(
        {"custom-mapping-read", "custom-mapping-write"} <= set(r.gaps) for r in rows
    )


def test_getattr_of_dynamically_imported_symbol_via_a_bound_factory():
    src = """from importlib import import_module
MAP={'a':'left:A','b':'right:B'}
class Maker:
    def resolve(self,full):
        mod, name=full.split(':',1)
        return getattr(import_module(mod),name)
def use():
    cls=Maker().resolve(MAP['b'])
    return cls(1).run()
"""
    rows = source(src, {"left.py": CLASSES, "right.py": CLASSES})
    assert targets(rows) == {"right.B", "right.B.__init__", "right.B.run"}


def test_representative_loader_is_a_real_import_not_a_name():
    src = (
        CLASSES
        + """def symbol_by_name(token): return A
def use(): return symbol_by_name('app:B')(1)
"""
    )
    assert not source(src)


def test_builtin_import_needs_verified_fromlist_and_level():
    src = "def use():return getattr(__import__('pkg.impl',fromlist=['A']),'A')(1)\n"
    files = {"pkg/__init__.py": "", "pkg/impl.py": CLASSES}
    assert targets(source(src, files)) == {"pkg.impl.A", "pkg.impl.A.__init__"}
    assert not source(src.replace(",fromlist=['A']", ""), files)
    assert not source(src.replace("fromlist=['A']", "fromlist=['A'],level=2"), files)


@pytest.mark.parametrize("key,expected", [("a", "One"), ("Two", "Two")])
def test_registration_default_uses_the_bound_name_or_class(key, expected):
    src = (
        CLASSES
        + """class C:
    entries={}
    @classmethod
    def add(cls,key=None):
        def install(x):
            cls.entries[key or x.__name__]=x
            return x
        return install
@C.add('a')
class One(A): pass
@C.add()
class Two(B): pass
"""
        + f"def use():return C.entries[{key!r}](1)\n"
    )
    rows = source(src)
    assert targets(rows) == {
        "app." + expected,
        "app." + ("A" if expected == "One" else "B") + ".__init__",
    }
    assert all(any(p.operation == "key-default" for p in r.path) for r in rows)
    assert all("registration-key" not in x.gaps for x in rows)


def test_selected_factory_function_owns_a_direct_result():
    src = (
        CLASSES
        + """def create(x):return A(x)
TABLE={'a':create}
"""
        + LOCAL
    )
    rows = source(src)
    assert targets(rows) == {"app.create", "app.A.run"}
    assert "invoke" in {s.operation for x in rows if x.target.endswith("run") for s in x.path}


def test_subclass_hook_uses_literal_attribute_and_bound_key():
    src = """REG={}
class Plugin:
    def __init_subclass__(cls):
        REG[cls.code]=cls
class Image(Plugin): code='image'
class Video(Plugin): code='video'
def use():return REG['image']()
"""
    rows = source(src)
    assert targets(rows) == {"app.Image"}
    assert all("implicit-hook" in x.gaps and x.level == "conditional" for x in rows)
    assert not source(
        src.replace("def __init_subclass__(cls)", "def __init_subclass__(cls,required)")
    )


def test_subclass_hook_has_iterated_literal_names():
    src = """REG={}
class Base:
    def __init_subclass__(cls,**kw):
        for item in cls.aliases:
            REG[item.lower().replace('_','-')]=cls
class A(Base): aliases=['First','First_A']
class B(Base): aliases=['Second','Other']
def use():return REG.get('first-a')()
"""
    rows = source(src)
    assert targets(rows) == {"app.A"}
    assert all("iteration-order" in x.gaps for x in rows)
    assert all(
        {
            "iter-init",
            "iter-next",
            "iteration-binding",
            "subclass-hook",
            "subclass-registration",
            "register",
        }
        <= {p.operation for p in x.path}
        for x in rows
    )
    assert not source(src.replace("['First','First_A']", "unknown"))


def test_subclass_hook_does_not_guess_a_name_or_skip_an_override():
    src = """REG={}
class Base:
    def __init_subclass__(cls):REG[cls.code]=cls
class Skip(Base):
    code='skip'
    def __init_subclass__(cls):pass
class Hidden(Skip):code='wanted'
class Plain:code='wanted'
def use():return REG['wanted']()
"""
    assert not source(src)


def test_wide_registry_declines_unknown_key_but_uses_incoming_default():
    from pythonstan.tcb_core.gates.indirection_v31.p03_support import WIDTH

    src = """REG={}
class Base:
    def __init_subclass__(cls):
        for name in cls.keys:
            REG[name.lower()]=cls
"""
    src += "".join(f"class C{i}(Base):keys=['key{i}']\n" for i in range(WIDTH + 1))
    src += "def use(name):return REG.get(name.lower())()\n"
    assert not source(src)
    rows = source(src + "DEFAULT='Key5'\ndef application(setting=DEFAULT):return use(setting)\n")
    assert targets(rows) == {"app.C5"}
    assert all(
        {"default-activation", "caller-reachability", "implicit-hook"} <= set(r.gaps) for r in rows
    )
    assert all(
        {"declared-default", "incoming", "caller-bind"} <= {p.operation for p in r.path}
        for r in rows
    )


def test_record_checker_rejects_spliced_sites_and_mismatched_target():
    from dataclasses import replace

    w = world(MODULE)
    base = next(scan(w))
    verify_rows(w, [base])
    wrong = base.path[0]._replace(operation="iteration-binding", site=base.statement)
    with pytest.raises(AssertionError):
        verify_rows(w, [replace(base, path=(wrong, *base.path[1:]))])
    with pytest.raises(AssertionError):
        verify_rows(w, [replace(base, target="app.B")])
