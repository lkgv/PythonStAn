"""Only tiny synthetic modules. No imports or execution of fixture code."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest
from tests.soundness.indirection.deferred_examples import BASE, USERS, world

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import Failure
from pythonstan.tcb_core.gates.indirection_v31.deferred_proof import check, questions, verify
from pythonstan.tcb_core.gates.indirection_v31.delayed import Proposal, Scanner
from pythonstan.tcb_core.gates.indirection_v31.p03_support import _span, ir

HOLDER = BASE.partition("class Abstract")[0]
TYPES = """class A:
    def __init__(self, value, *, attached):pass
class B:
    def __init__(self, value, *, attached, flag):pass
"""
DIRECT = HOLDER + TYPES


def analyze(code, others=None):
    w = world(code, others)
    engine = Scanner(w)
    rows = engine.scan()
    verify(w, rows)
    for r in rows:
        assert isinstance(r, Proposal)
        caller, call = w.layout[r.statement]
        assert caller.qualname == r.caller and _span(call) == r.span
        assert (
            isinstance(call, ir.IRCallStmt) and r.statement not in caller.compiler_only_dispatch_ids
        )
        assert r.runtime == r.order[0] and r.order[-1] == "builtins.object"
        assert r.target in w.keys and len(w.keys[r.target]) == 1
        assert r.level in ("open", "feasible")
        assert r.family in ("Delayed.template", "Delayed.producer", "Delayed.linked")
        assert all(t.site in w.layout for t in r.path)
        assert {"store-field", "load-field", "load-pack", "carrier", "receiver-c3"} <= {
            t.operation for t in r.path
        }
        assert r.path[-1].site == r.statement and r.path[-1].symbol == r.target
        if r.family == "Delayed.template":
            assert r.producer is None and r.consumer is None and r.level == "open"
            assert "external-class-entry" in r.gaps and "consumer-entry" in r.gaps
        if r.family == "Delayed.linked":
            for site in (r.producer, r.consumer):
                assert isinstance(w.layout[site][1], ir.IRCallStmt)
        if r.open_pos or r.open_kw:
            assert r.level == "open"
        if r.endpoint == "initializer":
            assert engine.member(r.runtime, "__init__").fn.qualname == r.target
        if r.endpoint == "allocator":
            assert engine.member(r.runtime, "__new__").fn.qualname == r.target
    return rows, engine


def records(code, owner="app.A", family=None, others=None):
    rows, _ = analyze(code, others)
    return tuple(
        r for r in rows if (not owner or r.runtime == owner) and (not family or family == r.family)
    )


def targets(rows):
    return {r.target for r in rows}


def test_direct_route():
    rows = records(DIRECT + "p=Deferred(A,1)\np.render(None)\n")
    assert targets(rows) == {"app.A", "app.A.__init__"}
    assert all(r.level == "feasible" and r.family == "Delayed.linked" for r in rows)
    assert all(r.minimum == 1 and r.keywords == ("attached",) for r in rows)
    assert all("mutable-carrier" in r.gaps for r in rows)
    with pytest.raises(FrozenInstanceError):
        rows[0].target = "bad"


def test_two_separate_physical_roots():
    linked = records(BASE + USERS, None, "Delayed.linked")
    assert targets(linked) == {
        "app.Abstract.__init__",
        "app.Abstract.__new__",
        "app.Beta.__init__",
        "app.Alpha",
        "app.Beta",
    }
    assert len(linked) == 6 and all(r.level == "feasible" for r in linked)
    roots = {
        r.runtime: {(x.producer, x.consumer) for x in linked if x.runtime == r.runtime}
        for r in linked
    }
    assert all(len(s) == 1 for s in roots.values())
    assert roots["app.Alpha"].isdisjoint(roots["app.Beta"])
    assert all(("flag" in r.keywords) == (r.runtime == "app.Beta") for r in linked)


def test_external_class_entries_are_separate_open_templates():
    rows = records(BASE, None)
    assert len(rows) == 9
    assert all(r.family == "Delayed.template" and r.open_pos and r.open_kw for r in rows)
    assert all("attached" in r.keywords for r in rows)
    assert all({"lacks-key", "has-key"} <= {s.operation for s in r.path} for r in rows)


def test_source_producer_missing_consumer_retains_gap():
    rows = records(DIRECT + "p=Deferred(A,1)\n")
    assert rows and all(
        r.family == "Delayed.producer" and "consumer-entry" in r.gaps and r.level == "open"
        for r in rows
    )


def test_no_cross_activation_splice():
    src = DIRECT + "a=Deferred(A,1,flag=True)\nb=Deferred(B,2)\na.render(None)\nb.render(None)\n"
    rows, s = analyze(src)
    assert not rows and len([q for q in s.denials if q.contradiction]) == 2


@pytest.mark.parametrize(
    "args,reason",
    [
        ("A", "missing_argument"),
        ("A,1,2", "too_many_positional"),
        ("A,1,value=2", "duplicate_argument"),
        ("A,1,other=2", "unexpected_keyword"),
        ("A,1,**{1:2}", "non_string_keyword"),
        ("A,1,**42", "non_mapping_spread"),
        ("A,*None", "non_iterable_star"),
        ("A,1,**unknown,other=2", "unexpected_keyword"),
        ("A,1,2,*args", "too_many_positional"),
        ("A,1,value=3,**kwargs", "duplicate_argument"),
    ],
)
def test_physical_contradictions(args, reason):
    rows, s = analyze(DIRECT + f"p=Deferred({args})\np.render(None)\n")
    assert not rows
    assert any(x.contradiction and x.reason == reason for x in s.denials), s.denials


@pytest.mark.parametrize(
    "operands",
    [
        "A,*args",
        "A,**kwargs",
        "A,*args,**kwargs",
        "A,1,**kwargs",
    ],
)
def test_only_unresolved_arity_is_open(operands):
    rows = records(DIRECT + f"p=Deferred({operands})\np.render(None)\n")
    assert rows and all(x.level == "open" for x in rows)


def test_vararg_must_not_erase_unknown_class_position():
    assert not records(DIRECT + "p=Deferred(*args,A,1)\np.render(None)\n")


def test_captured_mapping_override_is_not_a_call_duplicate():
    rows = records(DIRECT + "p=Deferred(A,1,attached='replaced')\np.render(None)\n")
    assert rows and all(r.level == "feasible" for r in rows)
    rows, s = analyze(DIRECT + "p=Deferred(A,1)\np.render(None,attached='duplicate')\n")
    assert not rows and any(e.reason == "duplicate_keyword" for e in s.denials)


def test_direct_duplicate_across_spreads_is_rejected():
    src = DIRECT.replace("**kw)", "**kw,attached=owner)")
    rows, s = analyze(src + "p=Deferred(A,1)\np.render(None)\n")
    assert not rows and any(e.reason == "duplicate_keyword" for e in s.denials)


def test_dict_display_overlay_and_explicit_replacement():
    src = DIRECT.replace(
        "dict(self.settings, attached=owner, **attrs)", "{**self.settings,'attached':owner,**attrs}"
    )
    rows = records(src + "p=Deferred(A,1,attached='old')\np.render(None,attached='new')\n")
    assert rows and all(x.level == "feasible" for x in rows)


def test_local_update_and_known_added_keyword():
    src = DIRECT.replace(
        "kw=dict(self.settings, attached=owner, **attrs)",
        "kw=self.settings.copy()\n        kw.update({'attached':owner})\n        kw['flag']=True",
    )
    rows = records(src + "p=Deferred(B,1)\np.render(None)\n", "app.B")
    assert rows and all(r.keywords == ("attached", "flag") for r in rows)
    assert all(any(p.operation == "mapping-update" for p in x.path) for x in rows)


def test_nested_tuple_expansion():
    src = DIRECT.replace("*self.pieces, **kw", "*(owner,*self.pieces), **kw")
    rows = records(src + "p=Deferred(A)\np.render(None)\n")
    assert rows and all(r.minimum == 1 for r in rows)
    assert not records(src + "p=Deferred(A,1)\np.render(None)\n")


def test_target_field_reassignment_invalidates_capture():
    assert not records(DIRECT + "p=Deferred(A,1)\np.cls=B\np.render(None)\n", None)
    assert not records(DIRECT + "p=Deferred(A,1)\nq=p\nq.settings={}\np.render(None)\n", None)


def test_other_method_reassignment_invalidates_capture():
    src = DIRECT.replace("    def render", "    def reset(self,x):self.cls=x\n    def render")
    assert not records(src + "p=Deferred(A,1)\np.render(None)\n")


def test_custom_holder_getattribute_refused():
    src = DIRECT.replace(
        "    def render", "    def __getattribute__(self,x):return other\n    def render"
    )
    assert not records(src + "p=Deferred(A,1)\np.render(None)\n")


def test_consumption_requires_a_stored_vector():
    src = DIRECT.replace("self.cls(*self.pieces, **kw)", "self.cls(*args,**attrs)")
    assert not records(src + "p=Deferred(A,1)\np.render(None)\n")


def test_no_generic_callable_or_class_by_name():
    src = (
        DIRECT
        + """def other(*a,**k):pass
p=Deferred(other,1)
p.render(None)
q=Deferred(unknown,2)
q.render(None)
"""
    )
    assert not records(src, None)


def test_holder_stores_class_from_bound_factory_actual():
    src = (
        DIRECT
        + """def make(kind,*values,**opts):
    return Deferred(kind,*values,**opts)
one=make(A,1)
two=make(B,2,flag=True)
one.render(None)
two.render(None)
"""
    )
    rows = records(src, None)
    assert len(rows) == 4 and all(
        r.family == "Delayed.linked" and r.level == "feasible" for r in rows
    )
    assert all(any(s.operation == "factory-entry" for s in r.path) for r in rows)


def test_bound_classmethod_factory_preserves_actual_receiver():
    src = (
        HOLDER
        + """class Base:
    @classmethod
    def defer(cls,*args,**kwargs):
        return Deferred(cls,*args,**kwargs)
    def __init__(self,x,*,attached):pass
class A(Base):pass
one=A.defer(1)
one.render(None)
"""
    )
    rows = records(src)
    assert targets(rows) == {"app.A", "app.Base.__init__"}


def test_guard_rejects_producer_where_allocator_is_taken():
    rows, s = analyze(BASE + "x=Alpha(1,attached='already')\nx.render(None)\n")
    assert not any(r.runtime == "app.Alpha" for r in rows)
    assert any(x.runtime == "app.Alpha" and x.reason == "guard_conflict" for x in s.denials)


def test_guard_rejects_deferred_call_that_captures_again():
    src = BASE.replace("dict(self.settings, attached=owner, **attrs)", "self.settings")
    rows, s = analyze(src + "x=Alpha(1)\nx.render(None)\n")
    assert not any(r.runtime == "app.Alpha" for r in rows)
    assert any(x.reason == "guard_conflict" and x.runtime == "app.Alpha" for x in s.denials)


def test_inverted_membership_guard():
    src = BASE.replace(
        "if 'attached' in kwargs:\n            return super().__new__(cls)\n        return Deferred(cls,*args,**kwargs)",
        "if 'attached' not in kwargs:\n            return Deferred(cls,*args,**kwargs)\n        return object.__new__(cls)",
    )
    rows = records(src + "x=Alpha(1)\nx.render(None)\n", "app.Alpha")
    assert len(rows) == 3 and all(r.level == "feasible" for r in rows)


@pytest.mark.parametrize("replacement", ["super(Abstract,cls).__new__(cls)", "object.__new__(cls)"])
def test_verified_allocator_alternatives(replacement):
    src = BASE.replace("super().__new__(cls)", replacement)
    assert records(src + "x=Alpha(1)\nx.render(None)\n", "app.Alpha")


@pytest.mark.parametrize(
    "replacement", ["super(Beta,cls).__new__(cls)", "super().__new__(other)", "unknown(cls)"]
)
def test_unverified_allocator_refused(replacement):
    src = BASE.replace("super().__new__(cls)", replacement)
    assert not records(src + "x=Alpha(1)\nx.render(None)\n", "app.Alpha")


def test_diamond_init_and_allocator_require_runtime_c3():
    src = (
        BASE
        + """class Child(Alpha,Beta):pass
x=Child(1,flag=True)
x.render(None)
"""
    )
    rows = records(src, "app.Child")
    assert targets(rows) == {"app.Child", "app.Beta.__init__", "app.Abstract.__new__"}
    assert all(
        r.order == ("app.Child", "app.Alpha", "app.Beta", "app.Abstract", "builtins.object")
        for r in rows
    )


def test_conflicting_c3_is_refused():
    src = (
        BASE
        + """class Left(Alpha,Beta):pass
class Right(Beta,Alpha):pass
class Impossible(Left,Right):pass
x=Impossible(1)
x.render(None)
"""
    )
    assert not records(src, "app.Impossible")


def test_intervening_allocator_blocks_object_assumption():
    src = (
        BASE
        + """class Other:
    def __new__(cls,*args,**kwargs):return other
class Child(Alpha,Other):pass
x=Child(1)
x.render(None)
"""
    )
    assert not records(src, "app.Child")


def test_external_base_refused():
    src = (
        BASE
        + """from unknown import Mixin
class Child(Mixin,Alpha):pass
x=Child(1)
x.render(None)
"""
    )
    assert not records(src, "app.Child")


def test_class_body_holder_access():
    src = (
        DIRECT
        + """class Page:
    item=Deferred(A,1)
Page.item.render(None)
"""
    )
    rows = records(src)
    assert rows and all(r.family == "Delayed.linked" and "class-state" in r.gaps for r in rows)


def test_import_and_signed_package_alias():
    files = {"pkg/__init__.py": "from .types import A as Target\n", "pkg/types.py": TYPES}
    src = HOLDER + "from pkg import Target as Alias\np=Deferred(Alias,1)\np.render(None)\n"
    rows = records(src, "pkg.types.A", others=files)
    assert targets(rows) == {"pkg.types.A", "pkg.types.A.__init__"}


def test_ambiguous_wildcard_is_not_identity():
    files = {
        "pkg/__init__.py": "from .x import *\nfrom .y import *\n",
        "pkg/x.py": TYPES,
        "pkg/y.py": TYPES,
    }
    src = HOLDER + "from pkg import A\np=Deferred(A,1)\np.render(None)\n"
    assert not records(src, None, others=files)


def test_no_ordinary_inline_class_or_callable():
    assert not records(TYPES + "A(1,attached=None)\n", None)


@pytest.mark.parametrize(
    "stored,pos,kw",
    [
        ("{'pos':pieces,'kw':settings}", "self.packet['pos']", "self.packet['kw']"),
        ("(pieces,settings)", "self.packet[0]", "self.packet[1]"),
    ],
)
def test_one_packet_with_two_physical_members(stored, pos, kw):
    src = DIRECT.replace(
        "self.pieces=pieces\n        self.settings=settings", f"self.packet={stored}"
    )
    src = src.replace("self.pieces", pos).replace("self.settings", kw)
    rows = records(src + "p=Deferred(A,1)\np.render(None)\n")
    assert targets(rows) == {"app.A", "app.A.__init__"}
    assert all(x.level == "feasible" for x in rows)
    assert all(sum(p.operation == "pack-member" for p in x.path) == 2 for x in rows)


def test_ordinary_tuple_and_dict_arguments_retained_by_holder():
    src = DIRECT.replace("*pieces, title=None, **settings", "pieces, settings")
    rows = records(src + "p=Deferred(A,(1,),{})\np.render(None)\n")
    assert rows and all(x.level == "feasible" for x in rows)


def test_constructor_copying_a_captured_tuple_and_mapping():
    src = DIRECT.replace("self.pieces=pieces", "self.pieces=tuple(pieces)").replace(
        "self.settings=settings", "self.settings=dict(settings)"
    )
    rows = records(src + "p=Deferred(A,1)\np.render(None)\n")
    assert rows and all(x.level == "feasible" for x in rows)


@pytest.mark.parametrize(
    "write",
    [
        "p.settings['invalid']=1",
        "p.settings.clear()",
        "del p.settings['x']",
        "setattr(p,'cls',B)",
        "p.settings.update({'x':2})",
        "alias=p.settings\nalias['new']=2",
    ],
)
def test_mutating_saved_fields_blocks_closed_replay(write):
    rows = records(DIRECT + f"p=Deferred(A,1)\n{write}\np.render(None)\n")
    assert not rows


def test_declaration_only_does_not_create_an_ordinary_factory_input():
    src = (
        DIRECT
        + """def factory(factory_class,*args,**kwargs):
    return Deferred(factory_class,*args,**kwargs)
"""
    )
    assert not records(src, None)


def test_consumer_declaration_arity_is_checked():
    rows, s = analyze(DIRECT + "p=Deferred(A,1)\np.render()\n")
    assert not rows and any(q.reason == "missing_argument" for q in s.denials)


def test_multiple_factories_preserve_receiver_and_vector():
    src = (
        DIRECT
        + """def left(kind,*a,**k):return Deferred(kind,*a,**k)
def right(kind,*a,**k):return Deferred(kind,*a,**k)
a=left(A,1)
b=right(B,1)
a.render(None)
b.render(None)
"""
    )
    rows, s = analyze(src)
    assert targets(rows) == {"app.A", "app.A.__init__"}
    assert any(q.runtime == "app.B" and q.reason == "missing_argument" for q in s.denials)


def test_guard_does_not_approve_a_perpetual_capture():
    src = BASE.replace(
        "        if 'attached' in kwargs:\n            return super().__new__(cls)\n", ""
    )
    rows, s = analyze(src + "p=Alpha(1)\np.render(None)\n")
    assert not rows
    assert any(q.reason == "repeated_capture" for q in s.denials)


def test_shadowed_super_refuses_the_allocating_route():
    src = "def fake():pass\nsuper=fake\n" + BASE + "x=Alpha(1)\nx.render(None)\n"
    assert not records(src, "app.Alpha")


def test_wildcard_import_requires_one_named_source():
    files = {
        "pkg/__init__.py": "from .types import *\n",
        "pkg/types.py": "__all__=('A',)\n" + TYPES,
    }
    src = HOLDER + "from pkg import A\np=Deferred(A,1)\np.render(None)\n"
    rows = records(src, "pkg.types.A", others=files)
    assert rows and all("module-export" in x.gaps for x in rows)


def test_class_in_an_independent_module_has_no_effect_on_name_resolution():
    src = HOLDER + "p=Deferred(A,1)\np.render(None)\n"
    assert not records(src, None, others={"other.py": TYPES})


def test_sketch_can_identify_one_of_two_linked_activations():
    w = world(
        DIRECT + "a=Deferred(A,1)\nb=Deferred(B,1,flag=True)\na.render(None)\nb.render(None)\n"
    )
    rows = Scanner(w).scan()
    (query,) = questions(w, rows)
    assert len(query.alternatives) == 2
    a, b = (o.choice for o in query.alternatives)
    assert a.producer != b.producer and a.consumer != b.consumer
    selected = check(w, a)
    assert selected.entry == "source-linked"
    assert all(r.producer == a.producer and r.consumer == a.consumer for r in selected.receipts)
    for tampered in (
        replace(a, producer=b.producer),
        replace(a, consumer=b.consumer),
        replace(a, stores=()),
        replace(a, fingerprint="bad"),
        replace(a, source="bad"),
    ):
        with pytest.raises(Failure):
            check(w, tampered)


def test_templates_cannot_acquire_an_implicit_source_entry():
    w = world(BASE)
    rows = Scanner(w).scan()
    (q,) = questions(w, rows)
    assert len(q.alternatives) == 3
    candidate = q.alternatives[0].choice
    assert candidate.producer is None
    assert check(w, candidate).entry == "open-template"
    with pytest.raises(Failure):
        check(w, replace(candidate, producer=candidate.carrier))
    stale = world(BASE.replace("flag", "required"))
    with pytest.raises(Failure):
        check(stale, candidate)


def test_structural_validation_refuses_forged_dispatch_and_key():
    w = world(BASE + USERS)
    rows = Scanner(w).scan()
    item = next(x for x in rows if x.endpoint == "initializer")
    with pytest.raises(Failure):
        verify(w, [replace(item, target="app.Other")])
    selected = next(p for p in item.path if p.operation == "load-pack")
    altered = tuple(p._replace(symbol="unrelated") if p is selected else p for p in item.path)
    with pytest.raises(Failure):
        verify(w, [replace(item, path=altered)])


def test_known_consumed_keyword_cannot_reappear_from_an_open_capture():
    src = HOLDER.replace(
        "def render(self, owner, **attrs):", "def render(self, owner, title=None, **attrs):"
    )
    src += """class A:
    def __init__(self, *, title, attached):pass
def apply(**unknown):
    p=Deferred(A,**unknown)
    return p.render(None,**unknown)
"""
    rows, s = analyze(src)
    assert not rows and any(q.reason == "required_keyword_excluded" for q in s.denials)


@pytest.mark.parametrize("field", ["type(self)", "self.__class__"])
def test_actual_receiver_class_from_instance_factory(field):
    src = (
        HOLDER
        + f"""class Base:
    def __init__(self,value=0,*,attached=None):pass
    def defer(self,*args,**kwargs):
        return Deferred({field},*args,**kwargs)
class A(Base):pass
one=A().defer(3)
one.render(None)
"""
    )
    rows = records(src)
    assert targets(rows) == {"app.A", "app.Base.__init__"}
    assert all(r.family == "Delayed.linked" for r in rows)
    assert all(any(p.operation == "runtime-class" for p in r.path) for r in rows)


def test_instance_factory_selects_its_own_constructor_actual():
    src = (
        DIRECT
        + """class Builder:
    def __init__(self, model):
        self.kind=model
    def defer(self,*operands,**settings):
        return Deferred(self.kind,*operands,**settings)

first=Builder(A)
second=Builder(B)
a=first.defer(1)
b=second.defer(1,flag=True)
a.render(None)
b.render(None)
"""
    )
    rows = records(src, None)
    assert targets(rows) == {"app.A", "app.A.__init__", "app.B", "app.B.__init__"}
    assert all(
        {"selector-store", "selector-load", "producer-object"} <= {s.operation for s in r.path}
        for r in rows
    )
    assert all(("flag" in r.keywords) == (r.runtime == "app.B") for r in rows)
    changed = src.replace("a=first.defer", "first.kind=B\na=first.defer")
    assert not records(changed)


def test_instance_with_invalid_initializer_cannot_trigger_a_factory():
    src = (
        DIRECT
        + """class Builder:
    def __init__(self, model, required):
        self.kind=model
    def defer(self,*operands):
        return Deferred(self.kind,*operands)
entry=Builder(A).defer(1)
entry.render(None)
"""
    )
    assert not records(src, None)


def test_keyword_instance_cannot_claim_the_runtime_class_of_a_shadowed_type():
    src = (
        DIRECT
        + """def type(obj):return A
class Builder:
    def defer(self,*a):return Deferred(type(self),*a)
entry=Builder().defer(1)
entry.render(None)
"""
    )
    assert not records(src, None)


@pytest.mark.parametrize(
    "marker",
    [
        "self.pieces,*self.pieces",
    ],
)
def test_repeated_unknown_positional_vector_is_not_independent(marker):
    src = (
        DIRECT.replace("*self.pieces, **kw", "*" + marker + ", **kw")
        + """def go(*args):
    x=Deferred(A,*args)
    return x.render(None)
"""
    )
    assert not records(src)


def test_repeated_unknown_mapping_is_not_independent():
    src = (
        DIRECT.replace("**kw)", "**self.settings,**self.settings,attached=owner)")
        + """def go(**kwargs):
    x=Deferred(A,**kwargs)
    return x.render(None)
"""
    )
    assert not records(src)


def test_direct_duplicate_known_pack_must_still_obey_python_arity():
    src = (
        DIRECT.replace("*self.pieces, **kw", "*self.pieces,*self.pieces, **kw")
        + "p=Deferred(A,1)\np.render(None)\n"
    )
    rows, s = analyze(src)
    assert not rows and any(x.reason == "too_many_positional" for x in s.denials)


@pytest.mark.parametrize(
    "argument,valid",
    [
        ("*{'key':1}", True),
        ("*{'key':1,'excess':2}", False),
        ("**dict([('value',1)])", True),
        ("**dict([('value',1),('value',2)])", True),
        ("**dict([('excess',1)])", False),
        ("**dict(['invalid'])", False),
        ("**dict([(1,2)])", False),
        ("**dict([('value',1,2)])", False),
        ("1,**dict('')", True),
        ("1,**dict('bad')", False),
    ],
)
def test_mapping_expansion_and_dictionary_pairs(argument, valid):
    rows, s = analyze(DIRECT + f"p=Deferred(A,{argument})\np.render(None)\n")
    assert bool(rows) == valid, (argument, rows, s.denials)
    if valid:
        assert all(x.level == "feasible" for x in rows)
    else:
        assert any(x.contradiction for x in s.denials)


def test_unknown_display_key_cannot_disappear_in_a_completion():
    src = DIRECT + "p=Deferred(A,1,**{dynamic:2})\np.render(None)\n"
    rows, s = analyze(src)
    assert not rows and any(
        x.reason == "unknown_keyword_label" and not x.contradiction for x in s.denials
    )


def test_shadowed_dict_cannot_supply_a_builtin_packet():
    src = "def dict(*args,**kwargs):return 42\n" + DIRECT + "p=Deferred(A,1)\np.render(None)\n"
    rows, s = analyze(src)
    assert not rows and any(x.reason == "shadowed_aggregate" for x in s.denials)


def test_repeated_open_nested_tuple_is_not_independent():
    src = DIRECT.replace("*self.pieces, **kw", "*(*self.pieces,*self.pieces), **kw")
    rows, s = analyze(src + "def go(*args):\n    p=Deferred(A,*args)\n    p.render(None)\n")
    assert not rows and any(x.reason == "correlated_positional_spread" for x in s.denials)


@pytest.mark.parametrize("container", ["list", "tuple"])
def test_empty_sequence_cannot_fill_in_a_required_argument(container):
    rows, s = analyze(DIRECT + f"p=Deferred(A,*{container}())\np.render(None)\n")
    assert not rows and any(x.reason == "missing_argument" for x in s.denials)
    rows, s = analyze(DIRECT + f"p=Deferred(A,*{container}([],[]))\np.render(None)\n")
    assert not rows and any(x.reason == "sequence_arity" for x in s.denials)
