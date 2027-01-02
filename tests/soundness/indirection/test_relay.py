"""Synthetic source-only tests. Native IR is built without importing snippets."""

import textwrap

import pytest

from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Limits, Relay, scan

from .synthetic import build


def rows(src):
    if isinstance(src, str):
        src = textwrap.dedent(src)
    return scan(build(src))


def pairs(src, level=None):
    return {(r.caller, r.target) for r in rows(src) if level is None or level == r.level}


def test_wrapper_forward_and_called_position():
    data = rows("""
        def d(f):
            def wrapper(*a,**kw):
                alias=f
                return alias(*a,**kw)
            return wrapper
        @d
        def original(x,*,z): pass
        def run():
            original(1,z=2)
    """)
    by = {(r.caller, r.target): r for r in data}
    assert set(by) == {("m.run", "m.d.<locals>.wrapper"), ("m.d.<locals>.wrapper", "m.original")}
    first = by["m.run", "m.d.<locals>.wrapper"]
    assert first.span == (10, 4, 10, 19)
    inner = by["m.d.<locals>.wrapper", "m.original"]
    assert inner.span == (5, 15, 5, 29)
    assert inner.level == "provenance"
    assert {"define", "apply", "bind", "formal", "alias", "capture", "call"} <= {
        s.operation for s in inner.path
    }


@pytest.mark.parametrize(
    "statement",
    [
        "return update_wrapper(w, f)",
        "update_wrapper(w, f)\n    return w",
        "w.__wrapped__=f\n    return w",
        "return wraps(f)(w)",
    ],
)
def test_wrapped_explicit_provenance(statement):
    src = (
        """from functools import wraps, update_wrapper
def d(f):
    def w(x):return 0
    """
        + statement
        + """
@d
def target(x):pass
def run():target.__wrapped__(1)
"""
    )
    assert ("m.run", "m.target") in pairs(src, "provenance")


def test_functor_wraps_decorator():
    assert ("m.run", "m.target") in pairs(
        """
        from functools import wraps as metadata
        def d(f):
            @metadata(f)
            def w(x):return 0
            return w
        @d
        def target(x):pass
        def run():target.__wrapped__(1)
    """,
        "provenance",
    )


def test_no_magic_wrapped():
    assert not rows("""
        def replace(f):
            def other(x):return x
            return other
        @replace
        def target(x):pass
        def run(): target.__wrapped__(1)
    """)


def test_replacement_does_not_leak_original():
    p = pairs("""
        def replace(f):
            def hidden(x):return f(x)
            def other(x):return x
            return other
        @replace
        def target(x):pass
        def run():target(3)
    """)
    assert p == {("m.run", "m.replace.<locals>.other")}


def test_identity_requires_actual_return():
    assert pairs("""
        def observe(fn):return fn
        @observe
        def target(x):pass
        def run():target(3)
    """) == {("m.run", "m.target")}
    assert not rows("""
        def observe(fn):pass
        @observe
        def target(x):pass
        def run():target(3)
    """)


def test_stacked_factory_method_and_partial():
    r = rows("""
        from functools import partial as fixed, wraps
        def outer(f):
            def w(self,*a,**k): return f(self,*a,**k)
            return w
        def factory(n):
            def d(f):
                @wraps(f)
                def inner(self,*a,**k):return fixed(f,self,n)(*a,**k)
                return inner
            return d
        class K:
            @outer
            @factory(2)
            def target(self,x,*,y):pass
        def run():K().target(y=3)
    """)
    q = "m.factory.<locals>.d.<locals>.inner"
    assert {(x.caller, x.target) for x in r} == {
        ("m.run", "m.outer.<locals>.w"),
        ("m.outer.<locals>.w", q),
        (q, "m.K.target"),
    }
    assert all(x.level == "provenance" for x in r)
    assert next(x for x in r if x.caller == q).family == "partial"


@pytest.mark.parametrize(
    "body",
    [
        "f(1,2)",
        "f(y=2)",
        "f(x=1)",
        "f(1,x=2)",
        "f(1, missing=3)",
        "f(1,2,*unknown)",
    ],
)
def test_known_wrong_arity(body):
    src = "def invoke(f):return " + body + "\ndef cb(x,/):pass\ninvoke(cb)"
    assert not rows(src)


def test_unresolved_star_stays_structural():
    data = rows("""
        def make(f):
            def w(*a,**kw):return f(*a,**kw)
            return w
        @make
        def cb(x):pass
    """)
    assert len(data) == 1 and data[0].level == "structural"
    assert set(data[0].gaps) == {"missing-invocation", "unknown-unpack"}


def test_partial_override_and_duplicate():
    assert pairs("""
        import functools as ft
        def f(x,y):pass
        def run():
            p=ft.partial(f,1,y=3)
            p(y=7)
    """) == {("m.run", "m.f")}
    assert not rows("""
        from functools import partial
        def f(x):pass
        def run():
            p=partial(f,x=1)
            p(3)
    """)


def test_default_argument_binds_real_source():
    assert ("m.submit", "m.cb") in pairs(
        """
        def cb(x):pass
        def submit(f=cb):f(2)
        submit()
    """,
        "provenance",
    )


def test_forwarded_pack_and_bound_callback():
    r = rows("""
        class Worker:
            def work(self,x,*,z):pass
        def dispatch(cb,*args,**kwargs):cb(*args,**kwargs)
        def relay(fn,*a,**kw):dispatch(fn,*a,**kw)
        relay(Worker().work,1,z=2)
    """)
    assert any(
        x.caller == "m.dispatch" and x.target == "m.Worker.work" and x.level == "provenance"
        for x in r
    )


def test_interleaved_activations_retain_closure():
    data = rows("""
        def make(cb):
            def w(x):return cb(x)
            return w
        def a(x):pass
        def b(x):pass
        lhs=make(a)
        rhs=make(b)
        lhs(1)
    """)
    assert ("m.make.<locals>.w", "m.a") in {
        (r.caller, r.target) for r in data if r.level == "provenance"
    }
    assert all(r.target != "m.b" for r in data if r.level == "provenance")


def test_imported_decorator_and_reexport():
    src = {
        "helpers": """def d(fn):
    def w(x):return fn(x)
    return w
""",
        "exports": "from helpers import d as wrap",
        "m": """from exports import wrap
@wrap
def cb(x):pass
def run():cb(2)
""",
    }
    assert ("helpers.d.<locals>.w", "m.cb") in pairs(src, "provenance")


@pytest.mark.parametrize(
    "source",
    [
        """def d(f):return mystery(f)
@d
def target():pass
target()""",
        """def d(f):return f
d = unknown
@d
def target():pass
target()""",
        """def cb():pass
def run(cb):cb()
run(unknown)""",
        """def cb():pass
def apply(fn):
    fn=unknown
    fn()
apply(cb)""",
        """from functools import partial
def cb():pass
def run(partial):
    g=partial(cb)
    g()
run(unknown)""",
        """def cb():pass
def wrap(f):return f
def nested(wrap):
    @wrap
    def target():pass
    target()
nested(unknown)""",
    ],
)
def test_shadowed_and_unknown(source):
    assert not rows(source)


CHANNEL = """class Signal:
    def __init__(self):self.listeners=[]
    def connect(self, cb):
        self.listeners.append(cb)
        return cb
    def fire(self, value):
        for listener in self.listeners:listener(value)
def a(x):pass
def b(x):pass
left=Signal()
right=Signal()
"""


def test_listener_same_instance():
    data = rows(CHANNEL + "left.connect(a)\nright.connect(b)\nleft.fire(1)")
    assert {(r.caller, r.target) for r in data} == {("m.Signal.fire", "m.a")}
    assert data[0].family == "listeners" and data[0].level == "provenance"


def test_listener_decorator_registration():
    data = rows(CHANNEL + "@left.connect\ndef handler(v):pass\nleft.fire(42)")
    assert any(r.caller == "m.Signal.fire" and r.target == "m.handler" for r in data)
    assert not any(r.caller == "m.Signal.connect" and r.target == "m.handler" for r in data)


@pytest.mark.parametrize(
    "suffix",
    [
        "left.connect(a)",
        "left.connect(a)\nright.fire(1)",
        "left.fire(1)\nleft.connect(a)",
        "left.connect(a)\nleft.listeners.clear()\nleft.fire(1)",
        "left.connect(a)\nleft.fire()",
        "left.connect(a, b)\nleft.fire(1)",
    ],
)
def test_registration_alone_and_channel_mismatch(suffix):
    assert not rows(CHANNEL + suffix)


def test_opaque_external_registration_cannot_imply_call():
    assert not rows("""
        from missing import bus
        @bus.connect
        def h(x):pass
        bus.emit(42)
        h(7)
    """)


def test_installed_scalar_distinct_receiver():
    src = """
        class Relay:
            def __init__(self,fn):self.callback=fn
            def trigger(self,x):self.callback(x)
        def a(x):pass
        def b(x):pass
        left=Relay(a)
        right=Relay(b)
        right.trigger(1)
    """
    assert pairs(src) == {("m.Relay.trigger", "m.b")}


def test_installed_competing_scalar_store():
    assert not rows("""
        class Relay:
            def __init__(self,fn):
                self.callback=fn
                self.callback=other
            def trigger(self,x):self.callback(x)
        def a(x):pass
        Relay(a).trigger(1)
    """)


def test_limits_and_determinism():
    world = build(CHANNEL + "left.connect(a)\nleft.fire(2)")
    assert scan(world) == scan(world)
    assert not Relay(world, Limits(path=2)).run()


def test_callback_specific_not_receiver_capture():
    assert not rows("""
        class X:
            def method(self):pass
        def factory():return X()
        def use():
            x=factory()
            def nested():x.method()
            nested()
            factory().method()
        use()
    """)


def test_return_guard_rejects_dead_paths():
    assert not rows("""
        def deco(fn):
            if False:return fn
            return unknown
        @deco
        def callback():pass
        callback()
    """)


def test_identity_with_selected_branch():
    data = rows("""
        def factory(toggle=False):
            def bind(fn):
                if toggle:fn=unknown(fn)
                return fn
            return bind
        @factory()
        def callback():pass
        callback()
    """)
    assert [(r.caller, r.target, r.level) for r in data] == [("m", "m.callback", "provenance")]


def test_guarded_registration_cannot_call_unknown_replacement():
    assert not rows("""
        def factory(toggle=False):
            def bind(fn):
                if toggle:fn=unknown(fn)
                return fn
            return bind
        @factory(True)
        def callback():pass
        callback()
    """)


def test_formal_bound_default_arg_selects_return():
    assert pairs("""
        def apply(cb=None):
            if cb is None:
                def missing(x):pass
                return missing
            return cb
        def present(x):pass
        apply(present)(1)
    """) == {("m", "m.present")}


def test_pack_index_real_binding():
    assert pairs(
        """
        def invoke(*handlers):
            handlers[0](1)
        def a(x):pass
        def b(x):pass
        invoke(a,b)
    """,
        "provenance",
    ) == {("m.invoke", "m.a")}


def test_module_wrapped_attribute_explicit():
    assert pairs(
        """
        def original(x):pass
        def replacement(x):pass
        replacement.__wrapped__=original
        replacement.__wrapped__(1)
    """,
        "provenance",
    ) == {("m", "m.original")}


def test_module_registration_list():
    assert ("m.trigger", "m.cb") in pairs(
        """
        handlers=[]
        def register(cb):
            handlers.append(cb)
            return cb
        @register
        def cb(x):pass
        def trigger(x):
            for fn in handlers:fn(x)
        trigger(2)
    """,
        "provenance",
    )


def test_conflicting_global_write():
    assert not rows("""
        def target():pass
        def change():
            global target
            target=unknown
        def invoke(fn):fn()
        change()
        invoke(target)
    """)


VARARGS_CHANNEL = """class Event:
    def __init__(self):
        self.callbacks=[]
    def connect(self,*args,**kw):
        def factory(transform=False):
            def attach(fn):
                if transform:fn=unknown(fn)
                self.callbacks.append(fn)
                return fn
            return attach
        if args and callable(args[0]):
            return factory(*args[1:], **kw)(args[0])
        return factory(*args, **kw)
    def notify(self,x):
        for cb in self.callbacks:cb(x)
signal=Event()
"""


def test_variadic_decorator_factory_matching_branch():
    data = rows(VARARGS_CHANNEL + "@signal.connect\ndef handler(x):pass\nsignal.notify(2)")
    assert any(
        r.caller == "m.Event.notify" and r.target == "m.handler" and r.level == "provenance"
        for r in data
    )


def test_variadic_decorator_conditional_negative():
    data = rows(
        VARARGS_CHANNEL + "@signal.connect(transform=True)\ndef handler(x):pass\nsignal.notify(2)"
    )
    assert not any(r.target == "m.handler" for r in data)


PROJECTED = """class Channel:
    def __init__(self):
        self.entries=[]
    def subscribe(self, handler, key):
        self.entries.append((key, handler))
        return handler
    def selected(self,key):
        chosen=[]
        for k,callback in self.entries:
            if k==key:chosen.append(callback)
        result=[]
        for fn in chosen:
            if fn is not None:result.append(fn)
        return result
    def notify(self,key):
        for item in self.selected(key):item(key)
def a(x):pass
def b(x):pass
left=Channel()
right=Channel()
"""


def test_filtered_projected_callback_source():
    data = rows(PROJECTED + "left.subscribe(a,1)\nright.subscribe(b,2)\nleft.notify(1)")
    installed = [r for r in data if r.caller == "m.Channel.notify"]
    assert [r.target for r in installed] == ["m.a"]
    assert installed[0].level == "structural"
    assert {"append", "unpack", "index", "iterate"} <= {s.operation for s in installed[0].path}


def test_conditional_rewrite_stays_structural():
    data = rows("""
        def invoke(cb,flag):
            if flag:cb=unknown(cb)
            cb(1)
        def handler(x):pass
        invoke(handler,choice)
    """)
    assert [(r.target, r.level) for r in data] == [("m.handler", "structural")]
    assert "conditional-rebind" in data[0].gaps


@pytest.mark.parametrize("call", ["invoke(handler,*unknown)", "invoke(handler,**unknown)"])
def test_empty_expansion_is_never_provenance(call):
    src = "def invoke(cb,*a,**kw):cb(1)\ndef handler(x):pass\n" + call
    data = rows(src)
    assert [(r.target, r.level) for r in data] == [("m.handler", "structural")]
    assert "empty-unpack" in data[0].gaps


@pytest.mark.parametrize("call", ["invoke(handler,*42)", "invoke(handler,**None)"])
def test_invalid_literal_pack_blocks(call):
    src = "def invoke(cb,*a,**kw):cb(1)\ndef handler(x):pass\n" + call
    assert not rows(src)


FILTERED_CHANNEL = """class Queue:
    def __init__(self):
        self.pending=[]
        self.cache={}
    def save(self,callback,key,adapt):
        if adapt:callback=converter(callback)
        self.pending.append((key,callback))
        return callback
    def connect(self,*args,**kw):
        def factory(key=None, adapt=False, retry=False):
            def attach(callback):
                options={'adapt':adapt}
                if retry:callback=replacement(callback)
                self.save(callback,key,options['adapt'])
                return callback
            return attach
        if args and callable(args[0]):
            return factory(*args[1:], **kw)(args[0])
        return factory(*args, **kw)
    def select(self,key):
        selected = None
        if cached:selected=self.cache.get(key)
        if selected is None:
            selected=[]
            for k,callback in self.pending:
                if k==key:selected.append(callback)
        result=[]
        for callback in selected:
            if isinstance(callback,Weak):
                callback=callback()
                if callback is not None:result.append(callback)
            else:result.append(callback)
        return result
    def emit(self,key,**opts):
        for callback in self.select(key):
            callback(source=self,key=key,**opts)
queue=Queue()
@queue.connect
def handler(source,key,**kw):pass
"""


def test_repeated_loop_variable_with_filtered_listener():
    got = rows(FILTERED_CHANNEL + "queue.emit(None)")
    assert any(
        r.caller == "m.Queue.emit" and r.target == "m.handler" and r.level == "structural"
        for r in got
    )
    assert not any(r.caller == "m.Queue.select" and r.target == "m.handler" for r in got)


def test_callback_overwritten_on_same_allocation():
    assert not rows("""
        class Event:
            def __init__(self,cb):self.cb=cb
            def emit(self):self.cb()
        def cb():pass
        obj=Event(cb)
        obj.cb=None
        obj.emit()
    """)


def test_overwrite_on_disjoint_object_does_not_disable():
    data = rows("""
        class Event:
            def __init__(self,cb):self.cb=cb
            def emit(self):self.cb()
        def cb():pass
        obj=Event(cb)
        other=Event(cb)
        other.cb=None
        obj.emit()
    """)
    assert [(x.target, x.level) for x in data] == [("m.cb", "provenance")]


def test_disjoint_callback_uses_each_definition():
    data = rows("""
        def outer(f):
            def w(x):return f(x)
            return w
        @outer
        def one(x):pass
        @outer
        def two(x):pass
        one(1)
    """)
    called = {(r.target, r.level) for r in data if r.caller == "m.outer.<locals>.w"}
    assert ("m.one", "provenance") in called
    assert ("m.two", "provenance") not in called


def test_whole_owner_class_rebinding_rejected():
    assert not rows("""
        class Event:
            def __init__(self,cb):self.cb=cb
            def emit(self):self.cb()
        def cb():pass
        obj=Event(cb)
        Event.emit=unknown
        obj.emit()
    """)


def test_stale_mutation_rejected_by_independent_audit():
    from .check_relay import check

    w = build(CHANNEL + "left.connect(a)\nleft.fire(3)")
    result = [x._asdict() for x in scan(w)]
    assert check(w, result)["call"] == 1
    result[0]["span"] = (1, 2, 3, 4)
    with pytest.raises(AssertionError):
        check(w, result)


def test_uncertain_install_can_never_promote_itself():
    from .check_relay import check

    w = build(FILTERED_CHANNEL + "queue.emit(None)")
    result = [x._asdict() for x in scan(w)]
    check(w, result)
    altered = next(x for x in result if x["level"] == "structural")
    altered["level"] = "provenance"
    with pytest.raises(AssertionError):
        check(w, result)


def test_explicit_filtered_key_mismatch():
    data = rows(PROJECTED + "left.subscribe(a,1)\nleft.notify(2)")
    assert not any(r.caller == "m.Channel.notify" for r in data)


def test_monkeypatched_functools_cannot_use_import_summary():
    assert not rows("""
        import functools
        def target():pass
        functools.partial=unknown
        p=functools.partial(target)
        p()
    """)


def test_conflicting_metadata_cannot_mask_unknown_assignment():
    assert not rows("""
        from functools import update_wrapper
        def original():pass
        def replacement():pass
        update_wrapper(replacement,original)
        replacement.__wrapped__=unknown
        replacement.__wrapped__()
    """)


def test_explicit_function_attribute_alias():
    assert ("m.run", "m.target") in pairs(
        """
        def decorator(fn):
            def w():pass
            w.connect=fn
            return w
        @decorator
        def target(x):pass
        def run():target.connect(1)
    """,
        "provenance",
    )


def test_standalone_partial_metadata_cannot_invent_original():
    assert not rows("""
        import functools
        def original():pass
        p=functools.partial(original)
        p.__wrapped__()
    """)


@pytest.mark.parametrize(
    "expression,eligible",
    [
        ("[fn for fn in self.listeners if keep(fn)]", True),
        ("[convert(fn) for fn in self.listeners if keep(fn)]", False),
        ("[fn for fn in unrelated if keep(fn)]", False),
        ("[fn for fn in self.listeners if False]", False),
        ("[]", False),
    ],
)
def test_filter_identity_and_replacement(expression, eligible):
    src = CHANNEL.replace(
        "    def fire", "    def prune(self):self.listeners=" + expression + "\n    def fire"
    )
    data = rows(src + "left.connect(a)\nleft.prune()\nleft.fire(1)")
    assert bool(data) is eligible
    if eligible:
        assert data[0].level == "structural" and "survives-filter" in data[0].gaps


@pytest.mark.parametrize(
    "operation,eligible",
    [
        ("kept.append(listener)", True),
        ("kept.append(replace(listener))", False),
        ("kept.append(listener)\n            kept.append(other)", False),
        ("kept.append(listener)\n            leak(kept)", False),
        ("listener=other\n            kept.append(listener)", False),
    ],
)
def test_same_record_retention_loop(operation, eligible):
    replacement = (
        """    def prune(self):
        kept=[]
        for listener in self.listeners:
            if expired(listener):continue
            """
        + operation
        + """
        self.listeners=kept
    def fire"""
    )
    src = CHANNEL.replace("    def fire", replacement)
    data = rows(src + "left.connect(a)\nleft.prune()\nleft.fire(1)")
    assert bool(data) is eligible
    if eligible:
        assert data[0].level == "structural" and "survives-filter" in data[0].gaps
        assert any(st.operation == "retain-append" for st in data[0].path)
