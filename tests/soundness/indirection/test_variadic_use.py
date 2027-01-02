"""Independent entry, pack, receiver and publication checks."""

from dataclasses import replace

import pytest
from tests.soundness.test_ordered_property_v31 import edges, run
from tests.soundness.test_widgets_v31 import make_world

from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.variadic_use import Scanner
from pythonstan.tcb_core.gates.witness_evidence_v31 import roots
from pythonstan.tcb_core.gates.witness_publication_v31 import current
from pythonstan.tcb_core.gates.witness_search_v31 import Search
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.options import FixpointPlan

BASE = """class Sink:
    def consume(self, item, *, flag=False):
        return item

class Host:
    def relay(self, out, item, **extras):
        out.consume(item, **extras)
"""
TRANSFER = """class Plugin:
    def keys(self, **items):
        return {"flag": True}
    def make(self, **items):
        return self.keys(**items)
    def consume(self, item, *, flag=False):
        return item

def relay(out, item, **values):
    values.update(out.make(**values))
    out.consume(item, **values)
"""


def menus(text, extra=False):
    w = make_world(text, "app", prefix=extra)
    scan = Scanner(w)
    rows = [r for r in scan.scan() if r.target.endswith(".consume")]
    return w, rows


def emit(w, *questions, **kwargs):
    ev = roots(w.units, (), (), None, (), (), w.tainted)
    engine = Search(w, replace(ev, **kwargs))
    plan = FixpointPlan(
        queries=tuple(questions),
        positive_events=True,
        conditional_events=True,
        independent_stages=True,
    )
    native.release(engine, plan)
    return engine.table


def query(w, row):
    d, steps = native.identify(w, "variadic", row)
    assert native.signed_target(row) and native.reason(w, row) is None
    assert steps[-1][-1] == row.target
    return d.query()


@pytest.mark.parametrize(
    "source",
    [
        BASE,
        BASE.replace("flag=False", "flag"),
        BASE.replace("        out.consume", "        extras['flag'] = True\n        out.consume"),
        BASE.replace(
            "        out.consume", "        extras.update({'flag': True})\n        out.consume"
        ),
        BASE.replace("out, item, **extras", "out, item, *args, **extras").replace(
            "item, **extras)\n", "*args, **extras)\n"
        ),
        TRANSFER,
        TRANSFER.replace("return self.keys(**items)", "return {}"),
        TRANSFER.replace("def relay(out,", "def relay(sibling, out,").replace(
            "out.make", "sibling.make"
        ),
    ],
)
def test_dynamic_pack(source):
    w, rows = menus(source)
    (row,) = rows
    q = query(w, row)
    t = emit(w, q)
    (event,) = t.events.values()
    assert not event.exact and event.receiver.ident is event.proof.anchor is None
    assert event.site == row.statement and t.count["producer_accepted"] == 1
    assert not emit(w).events
    other, changed = menus(source, True)
    assert query(other, changed[0]) == q and emit(other, q).events


@pytest.mark.parametrize(
    "text",
    [
        BASE.replace("item, **extras):", "item, extras):"),
        BASE.replace("item, *, flag=False", "item, miss, /"),
        BASE.replace("out, item, **extras", "out, item, flag, **extras").replace(
            "flag=False", "flag"
        ),
        BASE.replace("out.consume(item,", "out.consume(item, flag=False,").replace(
            "        out.consume", "        extras.update({'flag': True})\n        out.consume"
        ),
        BASE.replace("out.consume(item,", "out.consume(item, item=1,"),
        BASE.replace("out.consume(item, **extras)", "out.consume(item, **other)"),
        BASE.replace("out.consume(item, **extras)", "out.consume(item, **extras, **other)"),
        BASE.replace("        out.consume", "        out = None\n        out.consume"),
        BASE.replace("        out.consume", "        extras = {}\n        out.consume"),
        BASE.replace("        out.consume", "        other(extras)\n        out.consume"),
        BASE.replace("        out.consume", "        extras['bad'] = 4\n        out.consume"),
        BASE.replace(
            "        out.consume", "        extras.update({'item': 1})\n        out.consume"
        ),
        BASE.replace(
            "        out.consume", "        extras.update({'other': 1})\n        out.consume"
        ),
        BASE.replace(
            "        out.consume", "        extras.update({item: 1})\n        out.consume"
        ),
        BASE.replace("        out.consume", "        extras.pop('x')\n        out.consume"),
        BASE.replace(
            "        out.consume", "        extras.update(opaque(item))\n        out.consume"
        ),
        TRANSFER.replace("def make(self,", "def make(self, required,"),
        TRANSFER.replace("def keys(self,", "def keys(self, required,"),
        TRANSFER.replace("return self.keys", "return other.keys"),
        TRANSFER.replace("return self.keys", "return self.absent"),
        TRANSFER.replace("return self.keys", "items.clear()\n        return self.keys"),
        TRANSFER.replace("return self.keys", "yield self.keys"),
        TRANSFER.replace("return self.keys", "return self.make"),
        TRANSFER.replace('"flag": True', '"item": True'),
        TRANSFER.replace('"flag": True', "var: True"),
        TRANSFER.replace("out.make(**values)", "out.make(**unknown)"),
        TRANSFER.replace("out.make(**values)", "out.make()"),
    ],
)
def test_unproved_or_incoherent_packs(text):
    _, rows = menus(text)
    assert not rows


@pytest.mark.parametrize("text", [BASE, TRANSFER])
def test_current_data_and_untrusted_keys(text):
    w, rows = menus(text)
    (row,) = rows
    q = query(w, row)
    u, call = w.layout[row.statement]
    assert not emit(w, q, closed={row.statement}).events
    assert not emit(w, q, known={var(u.scope_id, "out")}).events
    assert not emit(w, q, known={var(u.scope_id, call.func_var)}).events
    assert not emit(w, q, exact={(row.statement, row.target)}).events
    bad = (*q.members[:-1], "trace=" + "0" * 64)
    assert not emit(w, replace(q, members=bad)).events
    assert not emit(w, replace(q, subject="1.2.3.4")).events
    assert not emit(w, replace(q, scope="other.fn")).events
    assert not emit(w, replace(q, members=("path=registry", *q.members[1:]))).events
    tx = emit(w, q, q)
    assert len(tx.events) <= 1
    assert not emit(menus(text.replace("def consume", "def gone"))[0], q).events


def test_real_solver_is_additive(tmp_path):
    w, rows = menus(TRANSFER)
    q = query(w, rows[0])
    before = run(tmp_path, TRANSFER)
    after = run(tmp_path, TRANSFER, q)
    pair = ("app.relay", "app.Plugin.consume")
    assert all(pair in seen for seen in edges(after, "HeuristicSeed"))
    assert edges(before, "Exact") == edges(after, "Exact")
    assert repr(before.pt_solver._vals) == repr(after.pt_solver._vals)
    assert dict(current(after.pt_solver).metrics)["producer_accepted"] == 1
