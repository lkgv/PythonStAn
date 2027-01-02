"""Fresh signed synthetic IR only. No model, project code or actual dispatch."""

from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.soundness.indirection.fixture import world

from pythonstan.tcb_core.gates import witness_routes_v31 as routes
from pythonstan.tcb_core.gates.indirection_v31.keywordflow import Scanner, guard
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused
from pythonstan.tcb_core.gates.witness_evidence_v31 import Evidence
from pythonstan.tcb_core.gates.witness_table_v31 import var

CORE = """class Service:
    def apply(self, head, *, value):pass
    def direct(self, head, item):
        data = {'value': item}
        self.apply(head, **data)
"""
PRODUCER = """class Service:
    def apply(self, head, *, value):pass
    def defaults(self, required):
        return {'value': required}
    def direct(self, head, item):
        data=self.defaults(item)
        self.apply(head, **data)
"""
SUPPLIED = """class Service:
    def apply(self, head, *, value):pass
class Stage:
    def deliver(self, obj, packet):
        return obj.apply(1, **packet)
def caller(client, receiver):
    opts = dict(value=5)
    return client.deliver(receiver, opts)
"""
FIELD = """class Owner:
    def __init__(self, flag, key=None):
        self.data = {'junk': 3}
        if flag:
            self.data['value'] = key
        self.data.pop('junk', None)
    def direct(self, head):
        self.apply(head, **self.data)
    def apply(self, head, *, value):pass
"""
EDIT = """class Service:
    def apply(self, head, *, value):pass
    def direct(self, head, item, **data):
        data.setdefault('value', item)
        data.pop('junk',None)
        self.apply(head, **data)
"""


def paths(src):
    w = world(src)
    scan = Scanner(w)
    out = scan.scan()
    for row in out:
        assert (
            row.level == "structural"
            and routes.reason(w, row) is None
            and routes.signed_target(row)
        )
        assert row.gaps and not set(row.gaps).intersection(
            {"open-arity", "empty-unpack", "unknown-unpack"}
        )
        assert len(row.path) <= 64
        assert all(
            step.site in w.layout and "$tmp_" not in step.symbol and "$ir_" not in step.symbol
            for step in row.path
        )
        assert any(step.operation == "checked-receiver" for step in row.path)
        assert row in Scanner(w).scan({row.statement})
        assert routes.identify(w, "keywordflow", row)[0].span == row.span
    return w, scan, [r for r in out if r.target.endswith(".apply")]


def accepted(src):
    w, scan, rows = paths(src)
    assert len(rows) == 1, (dict(scan.stats), dict(scan.refusals), rows)
    row = rows[0]
    assert scan.stats["entry_binds"] and scan.stats["exit_binds"]
    assert "value" in row.path[-2].symbol
    return w, row


def engine(w):
    empty = frozenset()
    return SimpleNamespace(world=w, ev=Evidence({}, {}, empty, empty, empty, empty, empty, empty))


@pytest.mark.parametrize(
    "src,op",
    [
        (CORE, "dict-literal"),
        (PRODUCER, "map-return"),
        (SUPPLIED, "supplier-call"),
        (EDIT, "dict-setdefault"),
        (FIELD, "packet-arm"),
    ],
)
def test_positive(src, op):
    w, row = accepted(src)
    assert op in {step.operation for step in row.path}
    runner = engine(w)
    guard(runner, row)
    host, stmt = w.layout[row.statement]
    arg = next(v for k, v in stmt.kw_args if k is None)
    load = w.single(host, stmt.func_var)
    for name, value in (
        ("closed", {stmt.stmt_id}),
        ("known", {var(host.scope_id, stmt.func_var)}),
        ("known", {var(host.scope_id, load.base_var)}),
        ("blocked", {var(host.scope_id, arg)}),
        ("blocked", {var(host.scope_id, load.base_var)}),
        ("polluted", {host.module_qualname}),
    ):
        bad = engine(w)
        bad.ev = replace(bad.ev, **{name: frozenset(value)})
        with pytest.raises(Refused):
            guard(bad, row)


def test_focus_scoped_and_replay():
    a, row = accepted(CORE)
    assert not Scanner(a).scan(set())
    b, row2 = accepted("CONST = 8\n" + CORE)
    assert routes.identify(a, "keywordflow", row)[0] != routes.identify(b, "keywordflow", row2)[0]
    with pytest.raises(Refused):
        guard(engine(b), row)


@pytest.mark.parametrize(
    "src",
    [
        CORE.replace("**data", "value=2, **data"),
        CORE.replace("head, *, value", "head, *, missing"),
        CORE.replace("head, *, value", "head, value, /"),
        CORE.replace("{'value': item}", "other"),
        CORE.replace("{'value': item}", "factory()"),
        CORE.replace("{'value': item}", "{item: item}"),
        CORE.replace("{'value': item}", "{2: item}"),
        CORE.replace("{'value': item}", "{'value': 1,'value': 2}"),
        CORE.replace("self.apply(head", "data['extra'] = 1\n        self.apply(head"),
        CORE.replace(
            "self.apply(head",
            "alias = data\n        alias.clear()\n        self.apply(head",
        ),
        CORE.replace("self.apply(head", "use(data)\n        self.apply(head"),
        CORE.replace("self.apply(head", "data.update(opaque)\n        self.apply(head"),
        CORE.replace("self.apply(head", "data.pop('x')\n        self.apply(head"),
        CORE.replace("self.apply(head", "if False: self.apply(head"),
        CORE.replace("self.apply(head", "return\n        self.apply(head"),
        CORE.replace("**data", "**data, **data"),
        CORE.replace("**data", "**opaque"),
        PRODUCER.replace("defaults(item)", "defaults()"),
        PRODUCER.replace("defaults(item)", "defaults(item, item)"),
        PRODUCER.replace("return {'value': required}", "return required"),
        SUPPLIED.replace("client.deliver(receiver, opts)", "client.deliver(opts)"),
        SUPPLIED.replace("client.deliver(receiver, opts)", "client.other(receiver, opts)"),
        SUPPLIED.replace("dict(value=5)", "dict(invalid=5)"),
        SUPPLIED.replace("dict(value=5)", "dict(source, value=5)"),
        SUPPLIED.replace("opts = dict", "dict = unknown\n    opts = dict"),
        FIELD.replace("if flag:", "if False:"),
        FIELD.replace("self.data.pop('junk', None)", "self.data.pop('value', None)"),
        FIELD.replace("self.data.pop('junk', None)", "self.data.update(unknown)"),
        FIELD.replace("self.apply(head,", "self.data=unknown\n        self.apply(head,"),
        EDIT.replace("data.pop('junk',None)", "data.clear()"),
        EDIT.replace("data.pop('junk',None)", "data.pop('value')"),
        EDIT.replace("data.pop('junk',None)", "data.update(unknown)"),
    ],
)
def test_refusal(src):
    _, _, rows = paths(src)
    assert not rows


def test_receiving_default_ambiguity():
    src = SUPPLIED.replace(
        "client.deliver(receiver, opts)", "client.deliver(receiver, {'other': True})"
    )
    assert not paths(src)[2]


def test_prior_call_veto():
    w, row = accepted(PRODUCER)
    site = next(x.site for x in row.path if x.operation == "provider-call")
    runner = engine(w)
    runner.ev = replace(runner.ev, closed={site}, exact={(site, "app.Other.defaults")})
    with pytest.raises(Refused):
        guard(runner, row)


def test_no_empty_forward():
    t = CORE.replace("head, item", "head, **data").replace("        data = {'value': item}\n", "")
    assert not paths(t)[2]


def test_indirect_recursion_refused():
    src = PRODUCER.replace(
        "return {'value': required}",
        "return self.parameters(required)\n"
        "    def parameters(self, item):\n        return self.defaults(item)",
    )
    assert not paths(src)[2]


@pytest.mark.parametrize(
    "src",
    [
        SUPPLIED.replace("deliver(receiver, opts)", "deliver(None, opts)"),
        SUPPLIED.replace("deliver(receiver, opts)", "deliver(opts, opts)"),
        "class Wrong:\n    pass\n"
        + SUPPLIED.replace("deliver(receiver, opts)", "deliver(Wrong(), opts)"),
        SUPPLIED.replace(
            "return client.deliver(receiver, opts)",
            "if False: return client.deliver(receiver, {'value': 4})",
        ),
        SUPPLIED.replace("return obj.apply", "if obj is None: return obj.apply"),
        CORE.replace("self.apply(head, **data)", "if False: self.apply(head, **{'value': 'a'})"),
        CORE.replace(
            "self.apply(head, **data)",
            "return\n        self.apply(head, **dict(value=1))",
        ),
        FIELD.replace("if flag:", "flag=False\n        if flag:"),
        FIELD.replace(
            "if flag:",
            "if flag is not None:\n            return\n        if flag is not None:",
        ),
    ],
)
def test_control_and_operand_refusals(src):
    assert not paths(src)[2]


def test_supplied_operand_and_packet_slots():
    w, row = accepted(SUPPLIED)
    step = next(s for s in row.path if s.operation == "supplier-operand")
    host, stmt = w.layout[step.site]
    slot = var(host.scope_id, stmt.pos_args[0][0])
    for kind in ("known", "blocked"):
        bad = engine(w)
        bad.ev = replace(bad.ev, **{kind: frozenset([slot])})
        with pytest.raises(Refused):
            guard(bad, row)


def test_tuple_component_operand():
    src = SUPPLIED.replace(
        "    opts = dict(value=5)\n    return client.deliver(receiver, opts)",
        "    for label, item in receiver:\n        x=item.name\n"
        "        opts=dict(value=x)\n        return client.deliver(item, opts)",
    )
    _w, row = accepted(src)
    assert "loop-component" in {x.operation for x in row.path}


PARENT = """from abc import ABCMeta, abstractmethod
class Visitor(metaclass=ABCMeta):
    @abstractmethod
    def visit(self): pass
    def prepare(self, item, **opts):
        return {'value': 3}
class Active(Visitor):
    def visit(self):pass
    def prepare(self, item, **opts):
        if item.enabled:
            item.touch()
        return super().prepare(item, **opts)
    def apply(self, head, *, value):pass
class Service:
    def handle(self, helper=None, **data):
        if helper is not None:
            data.update(helper.prepare(self, **data))
        if helper is not None:
            helper.apply(self, **data)
"""


def test_parent_origin():
    w, row = accepted(PARENT)
    assert {s.operation for s in row.path} >= {
        "parent-proxy",
        "parent-method",
        "dict-update",
    }
    assert len([s for s in row.path if s.operation == "provider-call"]) == 2
    guard(engine(w), row)
    proxy = next(x for x in row.path if x.operation == "parent-proxy")
    host, _ = w.layout[proxy.site]
    bad = engine(w)
    bad.ev = replace(bad.ev, known={var(host.scope_id, "self")})
    with pytest.raises(Refused):
        guard(bad, row)


@pytest.mark.parametrize(
    "src",
    [
        PARENT.replace("super().prepare(item, **opts)", "super().prepare(**opts)"),
        PARENT.replace("super().prepare(item, **opts)", "super().prepare(item, item, **opts)"),
        PARENT.replace("super().prepare(item, **opts)", "super().prepare(item, item=2, **opts)"),
        PARENT.replace("super().prepare(item, **opts)", "super(Other, item).prepare(item, **opts)"),
        PARENT.replace("class Active(Visitor)", "class Active(External,Visitor)"),
        PARENT.replace("class Active(Visitor)", "super = my_proxy\nclass Active(Visitor)"),
        PARENT.replace("def visit(self):pass", "@abstractmethod\n    def visit(self):pass"),
        PARENT.replace("item.touch()", "return {}"),
    ],
)
def test_parent_refusals(src):
    assert not paths(src)[2]


IMPORTED = """from config import settings as selected
class Service:
    def apply(self, head, *, value):pass
    def direct(self, head):
        return self.apply(head, **selected)
"""


def test_module_packet_and_alias():
    w = world(IMPORTED, {"config.py": "settings={'value': 3}\n"})
    scan = Scanner(w)
    rows = scan.scan()
    assert len(rows) == 1, (scan.refusals, scan.stats)
    row = rows[0]
    assert {"module-alias", "published-map"} <= {s.operation for s in row.path}
    guard(engine(w), row)
    trace = next(s for s in row.path if s.operation == "module-alias")
    host, op = w.layout[trace.site]
    bad = engine(w)
    bad.ev = replace(bad.ev, blocked={var(host.scope_id, op.target_var)})
    with pytest.raises(Refused):
        guard(bad, row)


@pytest.mark.parametrize(
    "extra",
    [
        "settings.clear()",
        "settings['extra']=5",
        "settings = unknown",
        "x=settings",
        "settings=dict()",
    ],
)
def test_module_changes(extra):
    w = world(IMPORTED, {"config.py": "settings={'value':3}\n" + extra + "\n"})
    assert not Scanner(w).scan()


def test_external_module_edit():
    w = world(
        IMPORTED,
        {
            "config.py": "settings={'value':3}\n",
            "edit.py": "from config import settings as options\noptions.clear()\n",
        },
    )
    assert not Scanner(w).scan()


NESTED = """class Helper:
    def __init__(self, x):pass
    def apply(self, head, *, value):pass
class Other:
    def apply(self, head, *, value):pass
class Service:
    class Selected(Helper):pass
    def start(self, head, **data):
        self.helper = self.Selected(3)
        data.update(value=1)
        return self.helper.apply(head, **data)
"""


def test_allocated_field():
    w, row = accepted(NESTED)
    assert row.target == "app.Helper.apply"
    assert "receiver-construction" in {s.operation for s in row.path}
    guard(engine(w), row)


@pytest.mark.parametrize(
    "src",
    [
        NESTED.replace("self.Selected(3)", "self.Selected()"),
        NESTED.replace("self.Selected(3)", "None"),
        NESTED.replace("self.Selected(3)", "self.Selected(3)\n        self.helper=Other()"),
    ],
)
def test_field_constructor_refusal(src):
    assert not paths(src)[2]


SIGNAL = """class Service:
    def apply(self, head, *, value):pass
class Stage:
    def deliver(self, obj, packet, flag):
        if flag:
            packet.setdefault('value', 5)
        return obj.apply(1, **packet)
def caller(client, receiver):
    opts = {}
    return client.deliver(receiver, opts, True)
"""


def test_binding_also_fixes_boolean_input():
    _w, row = accepted(SIGNAL)
    assert "literal-input" in {x.operation for x in row.path}
    assert not paths(SIGNAL.replace("opts, True", "opts, False"))[2]


def test_known_conflicting_writes():
    src = FIELD.replace("self.apply(head,", "self.reload()\n        self.apply(head,")
    src += "    def reload(self):\n        self.data.clear()\n"
    assert not paths(src)[2]


def test_default_origin():
    src = CORE.replace("head, item", "head, item=None").replace(
        "{'value': item}", "dict(item or {}, value=2)"
    )
    _w, row = accepted(src)
    assert "literal-default" in {x.operation for x in row.path}
    assert not paths(src.replace("item=None", "item"))[2]


def test_map_argument_conflict():
    w, row = accepted(SUPPLIED)
    sid = next(x.site for x in row.path if x.operation == "supplier-call")
    u, op = w.layout[sid]
    place = var(u.scope_id, op.pos_args[1][0])
    for key in ("known", "blocked"):
        e = engine(w)
        e.ev = replace(e.ev, **{key: {place}})
        with pytest.raises(Refused):
            guard(e, row)


def test_impossible_shared_condition():
    bad = FIELD.replace("if flag:", "if flag and flag is None:")
    assert not paths(bad)[2]
    bad = FIELD.replace(
        "self.data['value'] = key",
        "self.data['must'] = key\n        if flag is None:\n            self.data['value'] = key",
    )
    assert not paths(bad.replace("*, value", "*, value, must"))[2]


INHERITED = """from abc import ABCMeta, abstractmethod
class Visitor(metaclass=ABCMeta):
    @abstractmethod
    def visit(self): pass
    def defaults(self):
        return {"value": 3}
    def finish(self, head, *, value):pass
class Local(Visitor):
    def visit(self):pass
class Sink:
    def apply(self, head, *, value):pass
class Stage:
    def handle(self, helper, **data):
        data.update(helper.defaults())
        helper.finish(1, **data)
    def separate(self, helper, sink, **data):
        data.update(helper.defaults())
        sink.apply(1, **data)
"""
EXTRA = """from app import Visitor
class Peer(Visitor):
    def visit(self):pass
"""


def _directions(w):
    return {routes.identify(w, "keywordflow", row)[0]: row for row in Scanner(w).scan()}


def test_alternative_concrete_subclasses_keep_their_own_addresses():
    standalone = _directions(world(INHERITED))
    assert len(standalone) == 2
    w = world(INHERITED, {"aaa.py": EXTRA})
    merged = _directions(w)
    assert standalone.keys() <= merged.keys()
    by_class = {}
    for direction, row in merged.items():
        guard(engine(w), row)
        if direction.target == "app.Visitor.finish":
            (check,) = [x for x in row.path if x.operation == "checked-receiver"]
            (helper,) = [x for x in row.path if x.operation == "helper-receiver"]
            assert helper.symbol == check.symbol
            by_class[check.symbol] = row
    assert set(by_class) == {"app.Local", "aaa.Peer"}
    peer = by_class["aaa.Peer"]
    host, call = w.layout[peer.statement]
    load = w.single(host, call.func_var)
    place = var(host.scope_id, load.base_var)
    conflict = engine(w)
    conflict.ev = replace(conflict.ev, known={place}, anchors={place: [(1, 2, "app.Local", 3)]})
    with pytest.raises(Refused):
        guard(conflict, peer)
    blocked = engine(w)
    blocked.ev = replace(blocked.ev, blocked={place})
    with pytest.raises(Refused):
        guard(blocked, peer)


@pytest.mark.parametrize(
    "extra",
    [
        EXTRA + "    def defaults(self):return {'other': True}\n",
        EXTRA + "    def finish(self, head, *, wrong):pass\n",
        EXTRA.replace("    def visit(self):pass", "    pass"),
    ],
)
def test_inherited_route_cannot_borrow_a_siblings_provider(extra):
    w = world(INHERITED, {"aaa.py": extra})
    matches = [row for row in Scanner(w).scan() if row.caller == "app.Stage.handle"]
    assert len(matches) == 1
    assert {
        x.symbol for x in matches[0].path if x.operation in ("helper-receiver", "checked-receiver")
    } == {"app.Local"}


@pytest.mark.parametrize("copied_helper", [False, True])
def test_receiver_copies_must_share_the_provider_hypothesis(copied_helper):
    host, terminal = ("alias", "helper") if copied_helper else ("helper", "alias")
    src = INHERITED.replace(
        "data.update(helper.defaults())",
        f"temp = helper\n        alias = temp\n        data.update({host}.defaults())",
        1,
    ).replace("helper.finish", terminal + ".finish")
    peer = EXTRA + "    def defaults(self):return {'other': True}\n"
    w = world(src, {"aaa.py": peer})
    rows = [r for r in Scanner(w).scan() if r.caller == "app.Stage.handle"]
    assert len(rows) == 1
    guard(engine(w), rows[0])
    assert {
        x.symbol for x in rows[0].path if x.operation in ("helper-receiver", "checked-receiver")
    } == {"app.Local"}


def test_supplier_copy_cannot_be_a_different_receiver():
    src = SUPPLIED.replace(
        "return client.deliver(receiver, opts)",
        "alias = client\n    return client.deliver(alias, opts)",
    )
    assert not paths(src)[2]


def test_a_none_receiver_copy_cannot_supply_a_packet():
    src = INHERITED.replace(
        "data.update(helper.defaults())",
        "alias = helper\n        if helper is None:\n            data.update(alias.defaults())",
    )
    w = world(src)
    assert not any(row.caller == "app.Stage.separate" for row in Scanner(w).scan())


def test_supplier_copy_rechecks_the_original_slot():
    src = SUPPLIED.replace(
        "return client.deliver(receiver, opts)",
        "alias = receiver\n    return client.deliver(alias, opts)",
    )
    w, row = accepted(src)
    guard(engine(w), row)
    (supplier,) = [s for s in row.path if s.operation == "supplier-operand"]
    host, _ = w.layout[supplier.site]
    bad = engine(w)
    bad.ev = replace(bad.ev, blocked={var(host.scope_id, "receiver")})
    with pytest.raises(Refused):
        guard(bad, row)


def test_supplier_capture_rechecks_the_outer_slot():
    src = (
        SUPPLIED.partition("def caller")[0]
        + """def caller(client, receiver):
    alias = receiver
    def dispatch():
        opts = dict(value=5)
        return client.deliver(alias, opts)
    return dispatch()
"""
    )
    w, row = accepted(src)
    guard(engine(w), row)
    (supplier,) = [s for s in row.path if s.operation == "supplier-operand"]
    host, _ = w.layout[supplier.site]
    assert "alias" in host.free_vars
    owner = w.units[host.parent_scope_id]
    for name in ("alias", "receiver"):
        bad = engine(w)
        bad.ev = replace(bad.ev, blocked={var(owner.scope_id, name)})
        with pytest.raises(Refused):
            guard(bad, row)
